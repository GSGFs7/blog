import uuid

from django.db import models

from .base import BaseModel


class Guest(BaseModel):
    # prevent enumeration
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=50)
    email = models.EmailField()
    avatar = models.ForeignKey(
        "media_service.MirroredImage",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="guest_avatars",
    )
    avatar_source_url = models.TextField(blank=True, default="")
    is_admin = models.BooleanField(default=False)
    last_visit = models.DateTimeField(auto_now=True)

    @property
    def avatar_url(self) -> str:
        return self.avatar.url if self.avatar_id and self.avatar else ""

    def __str__(self):
        return self.name
