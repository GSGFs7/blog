import logging

from django.http import HttpRequest
from django.middleware import csrf
from ninja import Router, Status

from api.auth import ApiClientAuth, browser_csrf
from api.models import Comment, Post
from api.schemas import (
    CommentIdsSchema,
    CommentResponse,
    CommentSchema,
    IdSchema,
    MessageSchema,
    NewCommentSchema,
)
from api.schemas.comment import (
    BrowserCommentErrorSchema,
    BrowserCommentRequest,
    CommentCaptchaResponse,
    CommentChallengeRequest,
    CommentChallengeResponse,
)
from api.services.comment import (
    CommentError,
    CommentErrorCode,
    CommentService,
    GuestNotFound,
)

router = Router()
logger = logging.getLogger(__name__)

_ERROR_STATUS: dict[CommentErrorCode, int] = {
    CommentErrorCode.NOT_AUTHENTICATED: 401,
    CommentErrorCode.COMMENTS_DISABLED: 403,
    CommentErrorCode.RATE_LIMITED: 429,
    CommentErrorCode.POW_DISABLED: 404,
    CommentErrorCode.POST_NOT_FOUND: 404,
    CommentErrorCode.REPLY_TARGET_NOT_FOUND: 404,
    CommentErrorCode.CAPTCHA_REQUIRED: 400,
    CommentErrorCode.CAPTCHA_INVALID: 400,
    CommentErrorCode.CAPTCHA_CONSUMED: 409,
    CommentErrorCode.INVALID_CONTENT: 400,
    CommentErrorCode.CONTENT_TOO_COMPLEX: 400,
    CommentErrorCode.CAPTCHA_UNAVAILABLE: 503,
    CommentErrorCode.RENDERER_UNAVAILABLE: 503,
}


def _error_response(error: CommentError, *, browser: bool = True) -> Status:
    payload = {"message": str(error)}
    if browser:
        payload["code"] = error.code
    return Status(_ERROR_STATUS[error.code], payload)


@router.get(
    "/browser/captcha",
    response={200: CommentCaptchaResponse, 429: BrowserCommentErrorSchema},
)
async def browser_comment_captcha(request: HttpRequest):
    try:
        config = await CommentService.browser_captcha_config(request)
    except CommentError as exc:
        return _error_response(exc)
    csrf.get_token(request)
    return config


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
    try:
        return await CommentService.issue_browser_challenge(request, body.post_id)
    except CommentError as exc:
        return _error_response(exc)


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
    try:
        comment = await CommentService.submit_browser_comment(
            request,
            post_id=body.post_id,
            content=body.content,
            reply_to_id=body.reply_to_id,
            token=body.token,
            nonce=body.nonce,
        )
    except CommentError as exc:
        return _error_response(exc)
    return Status(201, {"id": comment.pk})


# get comment from id
@router.get(
    "/{int:comment_id}",
    response={200: CommentSchema, 404: MessageSchema, 500: MessageSchema},
)
async def get_comment(request, comment_id: int):
    try:
        return await CommentService.comments_for_response().aget(pk=comment_id)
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
        comment_ids = [pk async for pk in CommentService.comment_ids_for_post(post_id)]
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
            comment async for comment in CommentService.comments_for_post(post_id)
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
        comment = await CommentService.submit_client_comment(
            provider_key=body.provider_key,
            user_id=body.user_id,
            post_id=body.post_id,
            content=body.content,
            reply_to_id=body.reply_to_id,
            metadata=body.metadata.model_dump() if body.metadata else None,
        )
        return Status(200, {"id": comment.pk})
    except CommentError as exc:
        return _error_response(exc, browser=False)
    except GuestNotFound:
        return Status(404, {"message": "Guest not found"})
    except Exception as e:
        logger.error(e)
        return Status(500, {"message": "Internal Server Error"})
