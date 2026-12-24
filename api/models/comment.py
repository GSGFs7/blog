from collections.abc import Iterable

from django.core.cache import cache
from django.db import models, transaction
from django.utils.crypto import salted_hmac

from .base import BaseModel
from .guest import Guest
from .post import Post


class Comment(BaseModel):
    class Status(models.TextChoices):
        PUBLISHED = "published", "Published"
        PENDING = "pending", "Pending"
        SPAM = "spam", "Spam"
        DELETED = "deleted", "Deleted"

    content = models.TextField(max_length=10000)
    content_html = models.TextField(blank=True, default="")
    render_version = models.PositiveSmallIntegerField(default=0)

    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="comments")
    root = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.RESTRICT,
        related_name="replies",
    )
    reply_to = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="direct_replies",
    )
    guest = models.ForeignKey(
        Guest,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="comments",
    )
    author_name = models.CharField(max_length=50, blank=True, default="")
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PUBLISHED,
        db_index=True,
    )
    moderation_reason = models.CharField(max_length=255, blank=True, default="")
    ip_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)

    # interactive information
    user_agent = models.CharField(max_length=100, blank=True, default="unknown")
    OS = models.CharField(max_length=100, blank=True, default="unknown")
    platform = models.CharField(max_length=100, blank=True, default="unknown")
    browser = models.CharField(max_length=100, blank=True, default="unknown")
    browser_version = models.CharField(max_length=100, blank=True, default="unknown")

    class Meta(BaseModel.Meta):
        indexes = [
            models.Index(
                fields=["post", "status", "created_at"],
                name="comment_post_status_created",
            ),
            models.Index(
                fields=["post", "status", "root", "created_at"],
                name="comment_post_status_root_at",
            ),
        ]

    @property
    def is_anonymous(self) -> bool:
        return self.guest_id is None

    def __str__(self):
        return self.content[:10]


class CommentBlock(BaseModel):
    CACHE_KEY_SALT = "blog-comment-block-cache-v1"

    ip_hash = models.CharField(max_length=64, unique=True)
    reason = models.CharField(max_length=255, blank=True, default="")
    expires_at = models.DateTimeField(null=True, blank=True)

    @classmethod
    def cache_key(cls, ip_hash: str) -> str:
        digest = salted_hmac(
            cls.CACHE_KEY_SALT,
            ip_hash,
            algorithm="sha256",
        ).hexdigest()
        return f"comment_block:{digest}"

    @classmethod
    def invalidate_cache(cls, ip_hashes: Iterable[str]) -> None:
        keys = [
            cls.cache_key(ip_hash) for ip_hash in dict.fromkeys(ip_hashes) if ip_hash
        ]
        if keys:
            cache.delete_many(keys)

    @classmethod
    def invalidate_cache_on_commit(cls, ip_hashes: Iterable[str]) -> None:
        hashes = tuple(dict.fromkeys(ip_hash for ip_hash in ip_hashes if ip_hash))
        if hashes:
            transaction.on_commit(lambda: cls.invalidate_cache(hashes), robust=True)

    def __str__(self):
        return self.ip_hash
