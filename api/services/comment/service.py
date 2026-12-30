import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

from asgiref.sync import sync_to_async
from django.db import transaction
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.http import HttpRequest
from django.utils.crypto import salted_hmac

from api.markdown import CommentMarkdown, CommentRenderError, CommentTooComplexError
from api.models import Captcha, Comment, OAuthIdentity, Post
from api.rate_limit import ais_rate_limited
from api.services.turnstile import Turnstile, TurnstileUnavailable
from core.request import get_client_ip

from .errors import CommentError, CommentErrorCode, GuestNotFound
from .pow import CommentPoW

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class BrowserCommentContext:
    guest_id: UUID
    subject: str
    client_ip: str | None
    captcha: Captcha
    mode: str


@dataclass(frozen=True, slots=True)
class PoWProof:
    challenge_id: str
    expires_at: int
    issued_at: int


@dataclass(frozen=True, slots=True)
class TurnstileProof:
    token: str


type CaptchaProof = PoWProof | TurnstileProof | None


@dataclass(frozen=True, slots=True)
class ReplyTarget:
    root_id: int
    reply_to_id: int


class CommentService:
    IP_RATE_LIMIT = 60
    IP_RATE_WINDOW = 60
    GUEST_RATE_LIMIT = 10
    GUEST_RATE_WINDOW = 60

    _PUBLISHED_COMMENT_FILTER = Q(status=Comment.Status.PUBLISHED) & (
        Q(root__isnull=True)
        | Q(root__status__in=(Comment.Status.PUBLISHED, Comment.Status.DELETED))
    )
    _HAS_PUBLISHED_REPLIES = Exists(
        Comment.objects.filter(
            post_id=OuterRef("post_id"),
            root_id=OuterRef("pk"),
            status=Comment.Status.PUBLISHED,
        )
    )
    _VISIBLE_COMMENT_FILTER = _PUBLISHED_COMMENT_FILTER | (
        Q(root__isnull=True, status=Comment.Status.DELETED) & _HAS_PUBLISHED_REPLIES
    )

    @classmethod
    def visible_comments(cls) -> QuerySet[Comment]:
        return Comment.objects.filter(cls._VISIBLE_COMMENT_FILTER)

    @classmethod
    def comments_for_response(cls) -> QuerySet[Comment]:
        return (
            cls.visible_comments()
            .select_related("guest__avatar", "reply_to__guest")
            .only(
                "id",
                "content",
                "content_html",
                "render_version",
                "post_id",
                "root_id",
                "status",
                "author_name",
                "created_at",
                "updated_at",
                "guest__name",
                "guest__avatar__file",
                "reply_to__status",
                "reply_to__author_name",
                "reply_to__guest__name",
            )
        )

    @classmethod
    def comments_for_post(cls, post_id: int) -> QuerySet[Comment]:
        return (
            cls.comments_for_response()
            .filter(post_id=post_id)
            .order_by("created_at", "id")
        )

    @classmethod
    def comment_ids_for_post(cls, post_id: int) -> QuerySet[Comment, int]:
        return (
            cls.visible_comments()
            .filter(post_id=post_id)
            .order_by("created_at", "id")
            .values_list("id", flat=True)
        )

    @staticmethod
    async def _request_oauth_identity(
        request: HttpRequest,
    ) -> tuple[OAuthIdentity | None, str | None]:
        session_key = request.session.session_key
        if session_key is None:
            return None, None
        return await request.aoauth_identity(), session_key

    @classmethod
    async def _check_ip_limit(
        cls,
        client_ip: str | None,
        action: Literal["captcha", "challenge", "submit"],
        *,
        authenticated: bool,
    ) -> None:
        if client_ip is None:
            return
        key_prefix = f"comment_{action}_ip"
        scope = "oauth" if authenticated else "anon"
        ip_digest = salted_hmac(
            f"blog-comment-rate-limit-v1:{key_prefix}:{scope}",
            client_ip,
            algorithm="sha256",
        ).hexdigest()
        if await ais_rate_limited(
            f"{key_prefix}_{scope}",
            ip_digest,
            max_requests=cls.IP_RATE_LIMIT,
            window=cls.IP_RATE_WINDOW,
        ):
            raise CommentError(CommentErrorCode.RATE_LIMITED)

    @classmethod
    async def browser_captcha_config(cls, request: HttpRequest) -> dict[str, Any]:
        identity, _ = await cls._request_oauth_identity(request)
        authenticated = identity is not None
        await cls._check_ip_limit(
            get_client_ip(request), "captcha", authenticated=authenticated
        )

        captcha = await Captcha.acurrent()
        mode = captcha.mode if authenticated else captcha.anonymous_mode
        return {
            "mode": mode,
            "authenticated": authenticated,
            "allow_comments": captcha.allow_comments,
            "allow_anonymous": captcha.allow_anonymous,
            "turnstile_site_key": (
                captcha.turnstile_site_key if mode == Captcha.Mode.TURNSTILE else ""
            ),
        }

    @classmethod
    async def _browser_context(
        cls, request: HttpRequest, action: Literal["challenge", "submit"]
    ) -> BrowserCommentContext:
        identity, session_key = await cls._request_oauth_identity(request)
        client_ip = get_client_ip(request)
        await cls._check_ip_limit(client_ip, action, authenticated=identity is not None)

        captcha = await Captcha.acurrent()
        if not captcha.allow_comments:
            raise CommentError(CommentErrorCode.COMMENTS_DISABLED)
        if identity is None or session_key is None:
            raise CommentError(CommentErrorCode.NOT_AUTHENTICATED)
        if action == "challenge" and captcha.mode != Captcha.Mode.POW:
            raise CommentError(CommentErrorCode.POW_DISABLED)
        if await ais_rate_limited(
            f"comment_{action}_guest",
            str(identity.guest_id),
            max_requests=cls.GUEST_RATE_LIMIT,
            window=cls.GUEST_RATE_WINDOW,
        ):
            raise CommentError(CommentErrorCode.RATE_LIMITED)

        return BrowserCommentContext(
            guest_id=identity.guest_id,
            subject=CommentPoW.session_subject(session_key),
            client_ip=client_ip,
            captcha=captcha,
            mode=captcha.mode,
        )

    @staticmethod
    def _prepare_captcha(
        mode: str,
        *,
        token: str | None,
        nonce: int | None,
        subject: str,
        post_id: int,
    ) -> CaptchaProof:
        if mode == Captcha.Mode.POW:
            if token is None or nonce is None:
                raise CommentError(
                    CommentErrorCode.CAPTCHA_REQUIRED, "Proof of work is required"
                )
            if len(token) <= 512:
                proof = CommentPoW.verify_challenge(token, nonce, subject, post_id)
                if proof is not None:
                    return PoWProof(*proof)
            raise CommentError(
                CommentErrorCode.CAPTCHA_INVALID,
                "Invalid or expired comment challenge",
            )

        if mode == Captcha.Mode.TURNSTILE:
            cleaned = (token or "").strip()
            if not cleaned:
                raise CommentError(
                    CommentErrorCode.CAPTCHA_REQUIRED, "A Turnstile token is required"
                )
            if nonce is not None:
                raise CommentError(
                    CommentErrorCode.CAPTCHA_INVALID, "Invalid Turnstile token"
                )
            return TurnstileProof(cleaned)

        if mode == Captcha.Mode.NONE:
            return None
        raise CommentError(CommentErrorCode.CAPTCHA_UNAVAILABLE)

    @staticmethod
    async def _complete_captcha(
        captcha: Captcha, proof: CaptchaProof, *, remoteip: str | None
    ) -> None:
        if proof is None:
            return
        if isinstance(proof, PoWProof):
            if not await CommentPoW.consume_challenge(
                proof.challenge_id, proof.expires_at
            ):
                raise CommentError(
                    CommentErrorCode.CAPTCHA_CONSUMED,
                    "Comment challenge no longer available",
                )
            return

        if await Turnstile.is_consumed(proof.token):
            raise CommentError(
                CommentErrorCode.CAPTCHA_CONSUMED, "Turnstile token already used"
            )

        try:
            valid = await Turnstile.verify(
                proof.token,
                captcha.turnstile_hostnames.split(","),
                secret=captcha.turnstile_secret,
                remoteip=remoteip,
            )
        except TurnstileUnavailable as exc:
            raise CommentError(CommentErrorCode.CAPTCHA_UNAVAILABLE) from exc

        if not valid:
            raise CommentError(
                CommentErrorCode.CAPTCHA_INVALID, "Invalid Turnstile token"
            )
        if not await Turnstile.consume(proof.token):
            raise CommentError(
                CommentErrorCode.CAPTCHA_CONSUMED, "Turnstile token already used"
            )

    @classmethod
    async def _resolve_reply_target(
        cls, post_id: int, reply_to_id: int | None
    ) -> ReplyTarget | None:
        if reply_to_id is None:
            return None

        target = await (
            cls.visible_comments()
            .filter(pk=reply_to_id, post_id=post_id)
            .only("id", "root_id")
            .afirst()
        )
        if target is None:
            raise CommentError(CommentErrorCode.REPLY_TARGET_NOT_FOUND)

        return ReplyTarget(
            target.root_id if target.root_id is not None else target.pk, target.pk
        )

    @staticmethod
    def _lock_visible_reply_target(comment: Comment) -> bool:
        locked = Comment.objects.select_for_update().filter(post_id=comment.post_id)
        rows = {
            row.pk: row
            for row in locked.filter(pk__in=(comment.root_id, comment.reply_to_id))
            .only("id", "root_id", "status")
            .order_by("pk")
        }
        root = rows.get(comment.root_id)
        if (
            root is None
            or root.root_id is not None
            or root.status not in (Comment.Status.PUBLISHED, Comment.Status.DELETED)
        ):
            return False

        if comment.reply_to_id == comment.root_id:
            return (
                root.status == Comment.Status.PUBLISHED
                or locked.filter(
                    root_id=root.pk, status=Comment.Status.PUBLISHED
                ).exists()
            )

        target = rows.get(comment.reply_to_id)
        return (
            target is not None
            and target.root_id == root.pk
            and target.status == Comment.Status.PUBLISHED
        )

    @classmethod
    @sync_to_async  # Django support sync transaction only
    @transaction.atomic
    def _persist_comment(
        cls,
        comment: Comment,
        *,
        require_comments_enabled: bool,
    ) -> Comment:
        if require_comments_enabled:
            # lock captcha state
            captcha = Captcha.objects.select_for_update().filter(pk=1).first()
            if captcha is None or not captcha.allow_comments:
                raise CommentError(CommentErrorCode.COMMENTS_DISABLED)
        # lock reply
        if comment.reply_to_id is not None and not cls._lock_visible_reply_target(
            comment
        ):
            raise CommentError(CommentErrorCode.REPLY_TARGET_NOT_FOUND)
        comment.save(force_insert=True)
        return comment

    @classmethod
    async def _create_comment(
        cls,
        comment: Comment,
        target: ReplyTarget | None,
        *,
        require_comments_enabled: bool,
    ) -> Comment:
        if target is not None:
            comment.root_id = target.root_id
            comment.reply_to_id = target.reply_to_id

        try:
            html = await CommentMarkdown.arender_and_apply(comment)
        except CommentTooComplexError as exc:
            raise CommentError(CommentErrorCode.CONTENT_TOO_COMPLEX) from exc
        except CommentRenderError as exc:
            logger.exception("Failed to render comment markdown")
            raise CommentError(CommentErrorCode.RENDERER_UNAVAILABLE) from exc

        if not html:
            raise CommentError(CommentErrorCode.INVALID_CONTENT)
        return await cls._persist_comment(
            comment, require_comments_enabled=require_comments_enabled
        )

    @classmethod
    async def issue_browser_challenge(
        cls, request: HttpRequest, post_id: int
    ) -> dict[str, Any]:
        context = await cls._browser_context(request, "challenge")
        if not await Post.objects.filter(pk=post_id, status="published").aexists():
            raise CommentError(CommentErrorCode.POST_NOT_FOUND)

        token, difficulty, expires_at = CommentPoW.issue_challenge(
            context.subject, post_id
        )
        return {"token": token, "difficulty": difficulty, "expires_at": expires_at}

    @classmethod
    async def submit_browser_comment(
        cls,
        request: HttpRequest,
        *,
        post_id: int,
        content: str,
        reply_to_id: int | None = None,
        token: str | None = None,
        nonce: int | None = None,
    ) -> Comment:
        context = await cls._browser_context(request, "submit")
        cleaned = content.strip()
        if not cleaned or "\x00" in cleaned:
            raise CommentError(CommentErrorCode.INVALID_CONTENT)

        proof = cls._prepare_captcha(
            context.mode,
            token=token,
            nonce=nonce,
            subject=context.subject,
            post_id=post_id,
        )
        if not await Post.objects.filter(pk=post_id, status="published").aexists():
            raise CommentError(CommentErrorCode.POST_NOT_FOUND)

        target = await cls._resolve_reply_target(post_id, reply_to_id)
        await cls._complete_captcha(context.captcha, proof, remoteip=context.client_ip)
        comment = Comment(content=cleaned, post_id=post_id, guest_id=context.guest_id)
        return await cls._create_comment(comment, target, require_comments_enabled=True)

    @classmethod
    async def submit_client_comment(
        cls,
        *,
        provider_key: str,
        user_id: str,
        post_id: int,
        content: str,
        reply_to_id: int | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> Comment:
        """S2S API"""

        if not await Post.objects.filter(pk=post_id).aexists():
            raise CommentError(CommentErrorCode.POST_NOT_FOUND)
        guest_id = await (
            OAuthIdentity.objects.filter(
                provider__provider_key=provider_key, user_id=user_id
            )
            .values_list("guest_id", flat=True)
            .afirst()
        )
        if guest_id is None:
            raise GuestNotFound
        target = await cls._resolve_reply_target(post_id, reply_to_id)
        if "\x00" in content:
            raise CommentError(CommentErrorCode.INVALID_CONTENT)
        comment = Comment(
            content=content,
            post_id=post_id,
            guest_id=guest_id,
            **(metadata or {}),
        )
        return await cls._create_comment(
            comment, target, require_comments_enabled=False
        )
