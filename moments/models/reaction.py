from django.db import models

from .base import BaseModel
from .moment import Moment


class Sticker(BaseModel):
    slug = models.SlugField(max_length=64, unique=True)
    name = models.CharField(max_length=100)
    image = models.ForeignKey(
        "media_service.Image",
        on_delete=models.PROTECT,
        related_name="stickers",
    )
    sort_order = models.PositiveIntegerField(default=0, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)

    class Meta:
        ordering = ["sort_order", "slug"]

    @property
    def reaction_key(self) -> str:
        return f"sticker:{self.slug}"

    def is_referenced(self) -> bool:
        key = self.reaction_key
        return (
            MomentReaction.objects.filter(reaction_key=key).exists()
            or MomentGuestReaction.objects.filter(reaction_key=key).exists()
        )

    def __str__(self) -> str:
        return f"{self.name} ({self.slug})"


class MomentReaction(BaseModel):
    moment = models.ForeignKey(
        Moment,
        on_delete=models.CASCADE,
        related_name="anonymous_reactions",
    )
    reaction_key = models.CharField(max_length=128)
    count = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["moment", "reaction_key"],
                name="unique_moment_reaction_key",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.moment_id}:{self.reaction_key}={self.count}"


class MomentGuestReaction(models.Model):
    moment = models.ForeignKey(
        Moment,
        on_delete=models.CASCADE,
        related_name="guest_reactions",
    )
    guest = models.ForeignKey(
        "api.Guest",
        on_delete=models.CASCADE,
        related_name="moment_reactions",
    )
    reaction_key = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["moment", "guest", "reaction_key"],
                name="unique_moment_guest_reaction",
            ),
        ]
        indexes = [
            models.Index(
                fields=["moment", "reaction_key"],
                name="moment_guest_reaction_key_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.moment_id}:{self.guest_id}:{self.reaction_key}"
