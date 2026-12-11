"""Comment schemas."""

import datetime
from typing import List, Literal, Optional
from uuid import UUID

from ninja.schema import Schema
from pydantic import Field

from .base import PaginationSchema


class CommentSchema(Schema):
    id: int
    content: str
    post_id: int
    guest_id: UUID
    guest_name: str
    created_at: datetime.datetime
    updated_at: datetime.datetime
    avatar: str

    @staticmethod
    def resolve_guest_name(obj):
        return obj.guest.name

    @staticmethod
    def resolve_avatar(obj):
        return obj.guest.avatar_url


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
