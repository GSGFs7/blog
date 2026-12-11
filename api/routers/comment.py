import logging

from asgiref.sync import sync_to_async
from django.http import HttpRequest
from django.utils.html import escape
from ninja import Router, Status

from api.auth import ApiClientAuth
from api.models import Captcha, Comment, OAuthIdentity, Post
from api.rate_limit import ais_rate_limited, rate_limit
from api.routers.auth import oauth_session
from api.schemas import (
    CommentIdsSchema,
    CommentResponse,
    CommentSchema,
    IdSchema,
    MessageSchema,
    NewCommentSchema,
)
from api.schemas.comment import (
    BrowserCommentRequest,
    CommentCaptchaResponse,
    CommentChallengeRequest,
    CommentChallengeResponse,
)
from api.services.comment_pow import CommentPoW
from api.services.turnstile import Turnstile, TurnstileUnavailable
from api.tasks import mail_admins_task
from core.request import get_client_ip

router = Router()
logger = logging.getLogger(__name__)


@router.get(
    "/browser/captcha",
    auth=oauth_session,
    response={200: CommentCaptchaResponse, 401: MessageSchema, 429: MessageSchema},
)
@rate_limit("comment_captcha_ip", max_requests=60, window=60)
async def browser_comment_captcha(request: HttpRequest):
    captcha = await Captcha.acurrent()
    return {"mode": captcha.mode}


@router.post(
    "/browser/challenge",
    auth=oauth_session,
    response={
        200: CommentChallengeResponse,
        401: MessageSchema,
        403: MessageSchema,
        404: MessageSchema,
        429: MessageSchema,
    },
)
@rate_limit("comment_challenge_ip", max_requests=60, window=60)
async def browser_comment_challenge(
    request: HttpRequest,
    body: CommentChallengeRequest,
):
    identity = await request.aoauth_identity()
    session_key = request.session.session_key
    if identity is None or session_key is None:
        return Status(401, {"message": "Not authenticated"})

    captcha = await Captcha.acurrent()
    if captcha.mode != Captcha.Mode.POW:
        return Status(404, {"message": "Proof of work is disabled"})

    if await ais_rate_limited(
        "comment_challenge_guest",
        str(identity.guest_id),
        max_requests=10,
        window=60,
    ):
        return Status(429, {"message": "Too many requests"})

    if not await Post.objects.filter(
        pk=body.post_id,
        status="published",
    ).aexists():
        return Status(404, {"message": "Post not found"})

    token, difficulty, expires_at = CommentPoW.issue_challenge(
        session_key, body.post_id
    )
    return {"token": token, "difficulty": difficulty, "expires_at": expires_at}


def _prepare_captcha(
    captcha: Captcha,
    body: BrowserCommentRequest,
    session_key: str,
) -> tuple[tuple[str, int] | None, Status | None]:
    if captcha.mode == Captcha.Mode.POW:
        if body.token is None or body.nonce is None:
            return None, Status(400, {"message": "Proof of work is required"})
        if len(body.token) > 512:
            return None, Status(
                400, {"message": "Invalid or expired comment challenge"}
            )
        proof = CommentPoW.verify_challenge(
            body.token, body.nonce, session_key, body.post_id
        )
        if proof is None:
            return None, Status(
                400, {"message": "Invalid or expired comment challenge"}
            )
        return proof, None
    elif captcha.mode == Captcha.Mode.TURNSTILE:
        if body.nonce is not None or not (body.token or "").strip():
            return None, Status(400, {"message": "A Turnstile token is required"})
        return None, None
    elif captcha.mode == Captcha.Mode.NONE:
        return None, None

    return None, Status(503, {"message": "Captcha temporarily unavailable"})


async def _complete_captcha(
    captcha: Captcha,
    body: BrowserCommentRequest,
    proof: tuple[str, int] | None,
    *,
    remoteip: str | None,
) -> Status | None:
    if proof is not None:
        if not await CommentPoW.consume_challenge(*proof):
            return Status(409, {"message": "Comment challenge no longer available"})
        return None

    if captcha.mode == Captcha.Mode.TURNSTILE:
        turnstile_token = (body.token or "").strip()
        if await Turnstile.is_consumed(turnstile_token):
            return Status(409, {"message": "Turnstile token already used"})

        try:
            valid = await Turnstile.verify(
                turnstile_token,
                captcha.turnstile_hostnames.split(","),
                secret=captcha.turnstile_secret,
                remoteip=remoteip,
            )
        except TurnstileUnavailable:
            return Status(503, {"message": "Captcha temporarily unavailable"})

        if not valid:
            return Status(400, {"message": "Invalid Turnstile token"})
        if not await Turnstile.consume(turnstile_token):
            return Status(409, {"message": "Turnstile token already used"})

    return None


async def _notify_new_comment(comment_id: int, post_title: str) -> None:
    try:
        await sync_to_async(mail_admins_task.delay)(
            "had a new comment", f"had a new comment in post '{post_title}'"
        )
    except Exception:
        logger.exception("Could not enqueue notification for comment %s", comment_id)


@router.post(
    "/browser/new",
    auth=oauth_session,
    response={
        201: IdSchema,
        400: MessageSchema,
        401: MessageSchema,
        403: MessageSchema,
        404: MessageSchema,
        409: MessageSchema,
        429: MessageSchema,
        503: MessageSchema,
    },
)
@rate_limit("comment_submit_ip", max_requests=60, window=60)
async def browser_comment(request: HttpRequest, body: BrowserCommentRequest):
    identity = await request.aoauth_identity()
    session_key = request.session.session_key
    if identity is None or session_key is None:
        return Status(401, {"message": "Not authenticated"})

    if await ais_rate_limited(
        "comment_submit_guest",
        str(identity.guest_id),
        max_requests=10,
        window=60,
    ):
        return Status(429, {"message": "Too many requests"})

    content = body.content.strip()
    if not content or "\x00" in content:
        return Status(400, {"message": "Invalid comment content"})

    captcha = await Captcha.acurrent()
    proof, error = _prepare_captcha(captcha, body, session_key)
    if error is not None:
        return error

    post = await Post.objects.filter(
        pk=body.post_id,
        status="published",
    ).afirst()
    if post is None:
        return Status(404, {"message": "Post not found"})

    error = await _complete_captcha(
        captcha,
        body,
        proof,
        remoteip=get_client_ip(request),
    )
    if error is not None:
        return error

    comment = await Comment.objects.acreate(
        content=escape(content),
        post=post,
        guest_id=identity.guest_id,
    )
    await _notify_new_comment(comment.pk, post.title)

    return Status(201, {"id": comment.pk})


# get comment from id
@router.get(
    "/{int:comment_id}",
    response={200: CommentSchema, 404: MessageSchema, 500: MessageSchema},
)
async def get_comment(request, comment_id: int):
    try:
        return await Comment.objects.select_related("guest", "guest__avatar").aget(
            pk=comment_id
        )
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
            async for i in Comment.objects.filter(post_id=post_id).values_list(
                "id", flat=True
            )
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
            async for post_comment in Comment.objects.select_related(
                "guest", "guest__avatar"
            ).filter(post_id=post_id)
        ]
        return Status(200, {"comments": comments})
    except Exception as e:
        logger.error(e)
        return Status(500, {"message": "Internal Server Error"})


@router.post(
    "/new",
    response={200: IdSchema, 404: MessageSchema, 500: MessageSchema},
    auth=ApiClientAuth("comment:create"),
)
async def new_comment(request, body: NewCommentSchema):
    try:
        post = await Post.objects.aget(pk=body.post_id)
        identity = await OAuthIdentity.objects.select_related("guest").aget(
            provider__provider_key=body.provider_key,
            user_id=body.user_id,
        )

        comment = await Comment.objects.acreate(
            content=body.content, post=post, guest=identity.guest
        )
        if body.metadata is not None:
            comment.OS = body.metadata.OS
            comment.user_agent = body.metadata.user_agent
            comment.browser = body.metadata.browser
            comment.browser_version = body.metadata.browser_version
            comment.platform = body.metadata.platform
            await comment.asave()

        # tall admin had a new comment
        mail_admins_task.delay(
            "had a new comment", f"had a new comment in post '{post.title}'"
        )

        return Status(200, {"id": comment.pk})  # pk = id
    except Post.DoesNotExist:
        return Status(404, {"message": "Post not found"})
    except OAuthIdentity.DoesNotExist:
        return Status(404, {"message": "Guest not found"})
    except Exception as e:
        logger.error(e)
        return Status(500, {"message": "Internal Server Error"})
