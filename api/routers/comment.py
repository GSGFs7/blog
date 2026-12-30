import logging

from asgiref.sync import sync_to_async
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.http import HttpRequest
from django.middleware import csrf
from django.utils.crypto import salted_hmac
from ninja import Router, Status

from api.auth import ApiClientAuth, browser_csrf
from api.markdown import CommentMarkdown, CommentRenderError, CommentTooComplexError
from api.models import Captcha, Comment, OAuthIdentity, Post
from api.rate_limit import ais_rate_limited
from api.schemas import (
    CommentIdsSchema,
    CommentResponse,
    CommentSchema,
    IdSchema,
    MessageSchema,
    NewCommentSchema,
)
from api.schemas.comment import (
    BrowserCommentErrorCode,
    BrowserCommentErrorSchema,
    BrowserCommentRequest,
    CommentCaptchaResponse,
    CommentChallengeRequest,
    CommentChallengeResponse,
)
from api.services.comment_pow import CommentPoW
from api.services.turnstile import Turnstile, TurnstileUnavailable
from core.request import get_client_ip

router = Router()
logger = logging.getLogger(__name__)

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


def _visible_comments_for_response():
    return (
        Comment.objects.filter(_VISIBLE_COMMENT_FILTER)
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


def _browser_error(status: int, code: BrowserCommentErrorCode, message: str) -> Status:
    return Status(status, {"code": code, "message": message})


async def _resolve_reply_target(
    post_id: int, reply_to_id: int | None
) -> tuple[int | None, int | None, Status | None]:
    if reply_to_id is None:
        return None, None, None

    target = (
        await Comment.objects.filter(_VISIBLE_COMMENT_FILTER)
        .filter(pk=reply_to_id, post_id=post_id)
        .only("id", "root_id")
        .afirst()
    )
    if target is None:
        return (
            None,
            None,
            _browser_error(404, "reply_target_not_found", "Reply target not found"),
        )

    root_id = target.root_id if target.root_id is not None else target.pk
    return root_id, target.pk, None


def _lock_visible_reply_target(comment: Comment) -> bool:
    locked = Comment.objects.select_for_update().filter(post_id=comment.post_id)
    rows = {
        row.pk: row
        for row in locked.filter(pk__in=[comment.root_id, comment.reply_to_id])
        .only("id", "root_id", "status")
        .order_by("pk")
    }
    root = rows.get(comment.root_id)
    target = rows.get(comment.reply_to_id)
    if root is None or root.root_id is not None or target is None:
        return False
    if root.status not in (Comment.Status.PUBLISHED, Comment.Status.DELETED):
        return False
    if target != root:
        return target.root_id == root.pk and target.status == Comment.Status.PUBLISHED
    if root.status == Comment.Status.DELETED:
        return locked.filter(root_id=root.pk, status=Comment.Status.PUBLISHED).exists()
    return True


@sync_to_async
@transaction.atomic
def _create_comment(
    comment: Comment,
    success_status: int,
    *,
    require_comments_enabled: bool = False,
) -> Status:
    if require_comments_enabled:
        captcha = Captcha.objects.select_for_update().filter(pk=1).first()
        if captcha is None or not captcha.allow_comments:
            return _browser_error(403, "comments_disabled", "Comments are disabled")
    if comment.reply_to_id is not None and not _lock_visible_reply_target(comment):
        return _browser_error(404, "reply_target_not_found", "Reply target not found")
    comment.save(force_insert=True)
    return Status(success_status, {"id": comment.pk})


async def _request_oauth_identity(
    request: HttpRequest,
) -> tuple[OAuthIdentity | None, str | None]:
    session_key = request.session.session_key
    if session_key is None:
        return None, None
    return await request.aoauth_identity(), session_key


async def _is_browser_ip_rate_limited(
    request: HttpRequest,
    key_prefix: str,
    *,
    authenticated: bool,
    max_requests: int = 60,
    window: int = 60,
) -> bool:
    client_ip = get_client_ip(request)
    if client_ip is None:
        return False
    scope = "oauth" if authenticated else "anon"
    ip_digest = salted_hmac(
        f"blog-comment-rate-limit-v1:{key_prefix}:{scope}",
        client_ip,
        algorithm="sha256",
    ).hexdigest()
    return await ais_rate_limited(
        f"{key_prefix}_{scope}",
        ip_digest,
        max_requests=max_requests,
        window=window,
    )


@router.get(
    "/browser/captcha",
    response={200: CommentCaptchaResponse, 429: BrowserCommentErrorSchema},
)
async def browser_comment_captcha(request: HttpRequest):
    identity, _ = await _request_oauth_identity(request)
    authenticated = identity is not None
    if await _is_browser_ip_rate_limited(
        request,
        "comment_captcha_ip",
        authenticated=authenticated,
    ):
        return _browser_error(429, "rate_limited", "Too many requests")

    csrf.get_token(request)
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


@router.post(
    "/browser/challenge",
    auth=browser_csrf,
    response={
        200: CommentChallengeResponse,
        401: BrowserCommentErrorSchema,
        403: BrowserCommentErrorSchema,
        404: BrowserCommentErrorSchema,
        429: BrowserCommentErrorSchema,
    },
)
async def browser_comment_challenge(
    request: HttpRequest,
    body: CommentChallengeRequest,
):
    identity, session_key = await _request_oauth_identity(request)
    authenticated = identity is not None and session_key is not None
    if await _is_browser_ip_rate_limited(
        request,
        "comment_challenge_ip",
        authenticated=authenticated,
    ):
        return _browser_error(429, "rate_limited", "Too many requests")

    captcha = await Captcha.acurrent()
    if not captcha.allow_comments:
        return _browser_error(403, "comments_disabled", "Comments are disabled")
    if not authenticated:
        return _browser_error(401, "not_authenticated", "Not authenticated")
    if captcha.mode != Captcha.Mode.POW:
        return _browser_error(404, "pow_disabled", "Proof of work is disabled")

    if await ais_rate_limited(
        "comment_challenge_guest",
        str(identity.guest_id),
        max_requests=10,
        window=60,
    ):
        return _browser_error(429, "rate_limited", "Too many requests")

    if not await Post.objects.filter(
        pk=body.post_id,
        status="published",
    ).aexists():
        return _browser_error(404, "post_not_found", "Post not found")

    token, difficulty, expires_at = CommentPoW.issue_challenge(
        CommentPoW.session_subject(session_key), body.post_id
    )
    return {"token": token, "difficulty": difficulty, "expires_at": expires_at}


def _prepare_captcha(
    captcha: Captcha,
    body: BrowserCommentRequest,
    subject: str,
) -> tuple[tuple[str, int, int] | None, Status | None]:
    if captcha.mode == Captcha.Mode.POW:
        if body.token is None or body.nonce is None:
            return None, _browser_error(
                400, "captcha_required", "Proof of work is required"
            )
        if len(body.token) > 512:
            return None, _browser_error(
                400, "captcha_invalid", "Invalid or expired comment challenge"
            )
        proof = CommentPoW.verify_challenge(
            body.token, body.nonce, subject, body.post_id
        )
        if proof is None:
            return None, _browser_error(
                400, "captcha_invalid", "Invalid or expired comment challenge"
            )
        return proof, None
    elif captcha.mode == Captcha.Mode.TURNSTILE:
        if not (body.token or "").strip():
            return None, _browser_error(
                400, "captcha_required", "A Turnstile token is required"
            )
        if body.nonce is not None:
            return None, _browser_error(
                400, "captcha_invalid", "Invalid Turnstile token"
            )
        return None, None
    elif captcha.mode == Captcha.Mode.NONE:
        return None, None

    return None, _browser_error(
        503, "captcha_unavailable", "Captcha temporarily unavailable"
    )


async def _complete_captcha(
    captcha: Captcha,
    body: BrowserCommentRequest,
    proof: tuple[str, int, int] | None,
    *,
    remoteip: str | None,
) -> Status | None:
    if proof is not None:
        challenge_id, expires_at, _ = proof
        if not await CommentPoW.consume_challenge(challenge_id, expires_at):
            return _browser_error(
                409, "captcha_consumed", "Comment challenge no longer available"
            )
        return None

    if captcha.mode == Captcha.Mode.TURNSTILE:
        turnstile_token = (body.token or "").strip()
        if await Turnstile.is_consumed(turnstile_token):
            return _browser_error(
                409, "captcha_consumed", "Turnstile token already used"
            )

        try:
            valid = await Turnstile.verify(
                turnstile_token,
                captcha.turnstile_hostnames.split(","),
                secret=captcha.turnstile_secret,
                remoteip=remoteip,
            )
        except TurnstileUnavailable:
            return _browser_error(
                503, "captcha_unavailable", "Captcha temporarily unavailable"
            )

        if not valid:
            return _browser_error(400, "captcha_invalid", "Invalid Turnstile token")
        if not await Turnstile.consume(turnstile_token):
            return _browser_error(
                409, "captcha_consumed", "Turnstile token already used"
            )

    return None


@router.post(
    "/browser/new",
    auth=browser_csrf,
    response={
        201: IdSchema,
        400: BrowserCommentErrorSchema,
        401: BrowserCommentErrorSchema,
        403: BrowserCommentErrorSchema,
        404: BrowserCommentErrorSchema,
        409: BrowserCommentErrorSchema,
        429: BrowserCommentErrorSchema,
        503: BrowserCommentErrorSchema,
    },
)
async def browser_comment(request: HttpRequest, body: BrowserCommentRequest):
    identity, session_key = await _request_oauth_identity(request)
    authenticated = identity is not None and session_key is not None
    if await _is_browser_ip_rate_limited(
        request, "comment_submit_ip", authenticated=authenticated
    ):
        return _browser_error(429, "rate_limited", "Too many requests")

    captcha = await Captcha.acurrent()
    if not captcha.allow_comments:
        return _browser_error(403, "comments_disabled", "Comments are disabled")
    if not authenticated:
        return _browser_error(401, "not_authenticated", "Not authenticated")

    if await ais_rate_limited(
        "comment_submit_guest",
        str(identity.guest_id),
        max_requests=10,
        window=60,
    ):
        return _browser_error(429, "rate_limited", "Too many requests")

    content = body.content.strip()
    if not content or "\x00" in content:
        return _browser_error(400, "invalid_content", "Invalid comment content")

    proof, error = _prepare_captcha(
        captcha, body, CommentPoW.session_subject(session_key)
    )
    if error is not None:
        return error

    post = await Post.objects.filter(
        pk=body.post_id,
        status="published",
    ).afirst()
    if post is None:
        return _browser_error(404, "post_not_found", "Post not found")

    root_id, reply_to_id, error = await _resolve_reply_target(post.pk, body.reply_to_id)
    if error is not None:
        return error

    error = await _complete_captcha(
        captcha,
        body,
        proof,
        remoteip=get_client_ip(request),
    )
    if error is not None:
        return error

    try:
        comment_html = await CommentMarkdown.arender(content)
    except CommentTooComplexError:
        return _browser_error(
            400, "content_too_complex", "Comment content is too complex"
        )
    except CommentRenderError:
        logger.exception("Failed to render browser comment markdown")
        return _browser_error(
            503, "renderer_unavailable", "Comment renderer temporarily unavailable"
        )

    if not comment_html:
        return _browser_error(400, "invalid_content", "Invalid comment content")

    comment = Comment(
        content=content,
        post=post,
        guest_id=identity.guest_id,
        root_id=root_id,
        reply_to_id=reply_to_id,
    )
    CommentMarkdown.apply(comment, comment_html)

    return await _create_comment(comment, 201, require_comments_enabled=True)


# get comment from id
@router.get(
    "/{int:comment_id}",
    response={200: CommentSchema, 404: MessageSchema, 500: MessageSchema},
)
async def get_comment(request, comment_id: int):
    try:
        return await _visible_comments_for_response().aget(pk=comment_id)
    except Comment.DoesNotExist:
        return Status(404, {"message": "Not found"})
    except Exception as e:
        logger.error(e)
        return Status(500, {"message": "Internal Server Error"})


# get comment ids from post id
@router.get(
    "/post/{int:post_id}/ids",
    response={200: CommentIdsSchema, 404: MessageSchema, 500: MessageSchema},
)
async def get_comment_ids_from_post(request, post_id: int):
    try:
        if not await Post.objects.filter(pk=post_id).aexists():
            return Status(404, {"message": "Post not found"})
        comment_ids = [
            i
            async for i in Comment.objects.filter(
                _VISIBLE_COMMENT_FILTER,
                post_id=post_id,
            )
            .order_by("created_at", "id")
            .values_list("id", flat=True)
        ]
        return Status(200, {"ids": comment_ids})
    except Exception as e:
        logger.error(e)
        return Status(500, {"message": "Internal Server Error"})


# get all comment with content
@router.get(
    "/post/{int:post_id}",
    response={200: CommentResponse, 404: MessageSchema, 500: MessageSchema},
)
@router.get(
    "/post/{int:post_id}/all",
    response={200: CommentResponse, 404: MessageSchema, 500: MessageSchema},
)
async def get_all_comment_from_post(request, post_id: int):
    try:
        if not await Post.objects.filter(pk=post_id).aexists():
            return Status(404, {"message": "Post not found"})

        comments = [
            post_comment
            async for post_comment in _visible_comments_for_response()
            .filter(post_id=post_id)
            .order_by("created_at", "id")
        ]
        return Status(200, {"comments": comments})
    except Exception as e:
        logger.error(e)
        return Status(500, {"message": "Internal Server Error"})


@router.post(
    "/new",
    response={
        200: IdSchema,
        400: MessageSchema,
        404: MessageSchema,
        500: MessageSchema,
        503: MessageSchema,
    },
    auth=ApiClientAuth("comment:create"),
)
async def new_comment(request, body: NewCommentSchema):
    try:
        post = await Post.objects.aget(pk=body.post_id)
        identity = await OAuthIdentity.objects.select_related("guest").aget(
            provider__provider_key=body.provider_key,
            user_id=body.user_id,
        )
        root_id, reply_to_id, error = await _resolve_reply_target(
            post.pk, body.reply_to_id
        )
        if error is not None:
            return error

        if "\x00" in body.content:
            return Status(400, {"message": "Invalid comment content"})

        try:
            comment_html = await CommentMarkdown.arender(body.content)
        except CommentTooComplexError:
            return Status(400, {"message": "Comment content is too complex"})
        except CommentRenderError:
            logger.exception("Failed to render API client comment markdown")
            return Status(503, {"message": "Comment renderer temporarily unavailable"})

        if not comment_html:
            return Status(400, {"message": "Invalid comment content"})

        comment = Comment(
            content=body.content,
            post=post,
            guest=identity.guest,
            root_id=root_id,
            reply_to_id=reply_to_id,
            **(body.metadata.model_dump() if body.metadata else {}),
        )
        CommentMarkdown.apply(comment, comment_html)
        return await _create_comment(comment, 200)
    except Post.DoesNotExist:
        return Status(404, {"message": "Post not found"})
    except OAuthIdentity.DoesNotExist:
        return Status(404, {"message": "Guest not found"})
    except Exception as e:
        logger.error(e)
        return Status(500, {"message": "Internal Server Error"})
