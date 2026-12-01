from django.db import models

from .base import BaseModel


def mirrored_image_upload_path(instance: "MirroredImage", filename: str) -> str:
    return (
        f"mirror/"
        f"{instance.checksum[:2]}/"
        f"{instance.checksum[2:4]}/"
        f"{instance.checksum}.webp"
    )


class MirroredImage(BaseModel):
    checksum = models.CharField(max_length=64, unique=True)
    file = models.FileField(upload_to=mirrored_image_upload_path)
    width = models.PositiveIntegerField(default=0)
    height = models.PositiveIntegerField(default=0)
    file_size = models.PositiveIntegerField(default=0)
    is_animated = models.BooleanField(default=False)

    @property
    def url(self) -> str:
        return self.file.url if self.file else ""

    def __str__(self) -> str:
        return self.checksum[:12]
