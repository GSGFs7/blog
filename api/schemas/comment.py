"""Comment schemas."""

import datetime
from typing import List, Literal, Optional

from django.utils.crypto import salted_hmac
from ninja.schema import Schema
from pydantic import Field

from api.markdown import CommentMarkdown

from .base import MessageSchema, PaginationSchema


def _published_reply_target(obj):
    if obj.status == obj.Status.DELETED or obj.reply_to_id is None:
        return None
    target = obj.reply_to
    return (
        target if target is not None and target.status == obj.Status.PUBLISHED else None
    )


class CommentSchema(Schema):
    id: int
    content: str
    content_html: str
    post_id: int
    root_id: int | None
    reply_to_id: int | None
    reply_to_name: str | None
    author_key: str | None  # hide OAuth user's UUID
    guest_name: str
    is_anonymous: bool
    is_deleted: bool
    created_at: datetime.datetime
    updated_at: datetime.datetime
    avatar: str

    @staticmethod
    def resolve_is_deleted(obj) -> bool:
        return obj.status == obj.Status.DELETED

    @staticmethod
    def resolve_content(obj) -> str:
        return CommentMarkdown.resolve_html(obj)

    @staticmethod
    def resolve_content_html(obj) -> str:
        return CommentMarkdown.resolve_html(obj)

    @staticmethod
    def resolve_reply_to_id(obj) -> int | None:
        target = _published_reply_target(obj)
        return target.pk if target is not None else None

    @staticmethod
    def resolve_reply_to_name(obj) -> str | None:
        target = _published_reply_target(obj)
        if target is None:
            return None
        if target.guest_id is None:
            return target.author_name or None
        return target.guest.name

    @staticmethod
    def resolve_author_key(obj) -> str | None:
        if obj.status == obj.Status.DELETED or obj.guest_id is None:
            return None
        return salted_hmac(
            f"blog-comment-author-v1:{obj.post_id}",
            str(obj.guest_id),
            algorithm="sha256",
        ).hexdigest()[:16]

    @staticmethod
    def resolve_guest_name(obj):
        if obj.status == obj.Status.DELETED:
            return ""
        if obj.guest_id is None:
            return obj.author_name
        return obj.guest.name

    @staticmethod
    def resolve_avatar(obj):
        if obj.status == obj.Status.DELETED or obj.guest_id is None:
            return ""
        return obj.guest.avatar_url

    @staticmethod
    def resolve_is_anonymous(obj):
        return obj.status == obj.Status.DELETED or obj.guest_id is None


class CommentPaginationResponse(Schema):
    comments: List[CommentSchema]
    pagination: PaginationSchema


class CommentResponse(Schema):
    comments: List[CommentSchema]


class CommentIdsSchema(Schema):
    ids: List[int]


class NewCommentMetadataSchema(Schema):
    user_agent: str
    platform: str
    browser: str
    browser_version: str
    OS: str


class NewCommentSchema(Schema):
    provider_key: str
    user_id: str
    content: str
    post_id: int
    reply_to_id: int | None = Field(default=None, strict=True, gt=0, lt=2**63)
    metadata: Optional[NewCommentMetadataSchema] = None


class CommentChallengeRequest(Schema):
    post_id: int = Field(strict=True, gt=0, lt=2**63)


class CommentChallengeResponse(Schema):
    token: str
    difficulty: int
    expires_at: int


BrowserCommentErrorCode = Literal[
    "not_authenticated",
    "comments_disabled",
    "rate_limited",
    "pow_disabled",
    "post_not_found",
    "reply_target_not_found",
    "captcha_required",
    "captcha_invalid",
    "captcha_consumed",
    "invalid_content",
    "content_too_complex",
    "captcha_unavailable",
    "renderer_unavailable",
]


class BrowserCommentErrorSchema(MessageSchema):
    code: BrowserCommentErrorCode


class CommentCaptchaResponse(Schema):
    mode: Literal["none", "pow", "turnstile"]
    authenticated: bool
    allow_comments: bool
    allow_anonymous: bool
    turnstile_site_key: str = ""


class BrowserCommentRequest(CommentChallengeRequest):
    content: str = Field(min_length=1, max_length=10000)
    reply_to_id: int | None = Field(default=None, strict=True, gt=0, lt=2**63)
    token: str | None = Field(default=None, min_length=1, max_length=2048)
    nonce: int | None = Field(default=None, strict=True, ge=0, lt=2**32)
