from typing import Literal
from uuid import UUID

from ninja import Schema
from pydantic import Field, field_validator


class MomentImageUploadRequest(Schema):
    visibility: Literal["private", "public"] = "private"
    alt_text: str = Field(default="", max_length=255)

    @field_validator("alt_text", mode="before")
    @classmethod
    def strip_alt_text(cls, value: str) -> str:
        return value.strip() if isinstance(value, str) else value


class MomentImageUploadResponse(Schema):
    visibility: Literal["private", "public"]
    image_id: int | None = None
    private_image_uid: UUID | None = None
    url: str
    width: int
    height: int
    size: int
    mime_type: str
    original_name: str
    alt_text: str
