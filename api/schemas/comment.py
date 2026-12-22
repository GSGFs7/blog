"""Comment schemas."""

import datetime
from typing import List, Literal, Optional

from django.utils.crypto import salted_hmac
from ninja.schema import Schema
from pydantic import Field

from .base import PaginationSchema


class CommentSchema(Schema):
    id: int
    content: str
    post_id: int
    author_key: str | None  # hide OAuth user's UUID
    guest_name: str
    is_anonymous: bool
    created_at: datetime.datetime
    updated_at: datetime.datetime
    avatar: str

    @staticmethod
    def resolve_author_key(obj) -> str | None:
        if obj.guest_id is None:
            return None
        return salted_hmac(
            f"blog-comment-author-v1:{obj.post_id}",
            str(obj.guest_id),
            algorithm="sha256",
        ).hexdigest()[:16]

    @staticmethod
    def resolve_guest_name(obj):
        if obj.guest_id is None:
            return obj.author_name
        return obj.guest.name

    @staticmethod
    def resolve_avatar(obj):
        if obj.guest_id is None:
            return ""
        return obj.guest.avatar_url

    @staticmethod
    def resolve_is_anonymous(obj):
        return obj.guest_id is None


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
    metadata: Optional[NewCommentMetadataSchema]


class CommentChallengeRequest(Schema):
    post_id: int = Field(strict=True, gt=0, lt=2**63)


class CommentChallengeResponse(Schema):
    token: str
    difficulty: int
    expires_at: int


class CommentCaptchaResponse(Schema):
    mode: Literal["none", "pow", "turnstile"]


class BrowserCommentRequest(CommentChallengeRequest):
    content: str = Field(min_length=1, max_length=10000)
    token: str | None = Field(default=None, min_length=1, max_length=2048)
    nonce: int | None = Field(default=None, strict=True, ge=0, lt=2**32)
