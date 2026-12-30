import uuid

from django.db import models
from django.utils import timezone

from .base import BaseModel


class Moment(BaseModel):
    class Visibility(models.TextChoices):
        PRIVATE = "private", "Private"
        PUBLIC = "public", "Public"

    uid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )
    author = models.ForeignKey(
        "api.Guest",
        on_delete=models.PROTECT,
        related_name="moments",
    )
    content = models.TextField(blank=True, default="")
    content_html = models.TextField(blank=True, default="")
    visibility = models.CharField(
        max_length=16,
        choices=Visibility,
        default=Visibility.PRIVATE,
        db_index=True,
    )
    is_pinned = models.BooleanField(default=False, db_index=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    published_at = models.DateTimeField(default=timezone.now, db_index=True)
    tags = models.ManyToManyField("api.Tag", blank=True, related_name="moments")

    class Meta:
        ordering = ["-published_at", "-uid"]
        indexes = [
            models.Index(
                fields=[
                    "visibility",
                    "is_archived",
                    "is_pinned",
                    "-published_at",
                    "-uid",
                ],
                name="moment_public_timeline_idx",
            ),
            models.Index(
                fields=["author", "-published_at"],
                name="moment_author_timeline_idx",
            ),
        ]

    @property
    def is_public(self) -> bool:
        return self.visibility == self.Visibility.PUBLIC and not self.is_archived

    def __str__(self) -> str:
        stripped = self.content.strip()
        preview = stripped.splitlines()[0][:40] if stripped else ""
        return f"{self.uid} ({preview})" if preview else str(self.uid)
