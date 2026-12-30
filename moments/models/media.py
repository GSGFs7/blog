import uuid

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from .base import BaseModel
from .moment import Moment


class PrivateImage(BaseModel):
    uid = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False,
        db_index=True,
    )

    checksum = models.CharField(max_length=64, unique=True, db_index=True)
    storage_key = models.CharField(max_length=255, unique=True)
    original_name = models.CharField(max_length=255, blank=True, default="")
    alt_text = models.CharField(max_length=255, blank=True, default="")
    uploader = models.ForeignKey(
        "api.Guest",
        on_delete=models.PROTECT,
        related_name="private_images",
    )
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    size = models.PositiveIntegerField()
    mime_type = models.CharField(max_length=50)
    etag = models.CharField(max_length=128, blank=True, default="")

    class Meta:
        ordering = ["-created_at"]

    @property
    def proxy_url(self) -> str:
        return f"/api/moments/media/private/{self.uid}"

    @property
    def http_etag(self) -> str:
        return f'"{self.checksum}"'

    def __str__(self) -> str:
        return self.original_name or str(self.uid)


class MomentImage(BaseModel):
    moment = models.ForeignKey(
        Moment,
        on_delete=models.CASCADE,
        related_name="images",
    )
    public_image = models.ForeignKey(
        "media_service.Image",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="moment_images",
    )
    private_image = models.ForeignKey(
        PrivateImage,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="moment_images",
    )
    position = models.PositiveIntegerField(default=0)
    alt_text = models.CharField(max_length=255, blank=True, default="")
    is_inline = models.BooleanField(default=False)

    class Meta:
        ordering = ["position", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["moment", "position"],
                name="unique_moment_image_position",
            ),
            models.CheckConstraint(
                condition=(
                    Q(public_image__isnull=False, private_image__isnull=True)
                    | Q(public_image__isnull=True, private_image__isnull=False)
                ),
                name="moment_image_exactly_one_target",
            ),
        ]

    def clean(self) -> None:
        super().clean()
        has_public = self.public_image_id is not None
        has_private = self.private_image_id is not None
        if has_public == has_private:
            raise ValidationError(
                "MomentImage must reference exactly one of "
                "public_image or private_image."
            )

    def __str__(self) -> str:
        target = self.public_image_id or self.private_image_id
        return (
            f"MomentImage(moment={self.moment_id}, "
            f"pos={self.position}, target={target})"
        )
