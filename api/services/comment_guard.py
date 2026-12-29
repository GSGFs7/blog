import hashlib
import ipaddress
from dataclasses import dataclass, field
from typing import Literal

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.db import Error as DBError
from django.http.request import HttpRequest
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django_redis import get_redis_connection
from django_redis.exceptions import ConnectionInterrupted
from redis.exceptions import NoScriptError, RedisError

from api.models.comment import CommentBlock
from core.ip import normalize_ip
from core.request import get_client_ip

__all__ = (
    "AnonymousSubject",
    "CommentAction",
    "CommentGuard",
    "CommentGuardForbidden",
    "CommentGuardRateLimited",
    "CommentGuardUnavailable",
)

type CommentAction = Literal["challenge", "submit"]
type RateLimitScope = Literal["subject", "network"]


@dataclass(frozen=True, slots=True)
class AnonymousSubject:
    ip_bucket: str = field(repr=False)
    network_bucket: str = field(repr=False)
    ip_hash: str


@dataclass(frozen=True, slots=True)
class RateLimitRule:
    scope: RateLimitScope
    limit: int
    window: int


CHALLENGE_RULES = (
    RateLimitRule("subject", 8, 60),
    RateLimitRule("subject", 25, 900),
)
SUBMIT_RULES = (
    RateLimitRule("subject", 2, 60),
    RateLimitRule("subject", 5, 900),
    RateLimitRule("subject", 15, 86400),
    RateLimitRule("network", 12, 900),
    RateLimitRule("network", 40, 86400),
)
RATE_LIMIT_RULES: dict[CommentAction, tuple[RateLimitRule, ...]] = {
    "challenge": CHALLENGE_RULES,
    "submit": SUBMIT_RULES,
}


_CACHE_ERRORS = (RedisError, ConnectionInterrupted, OSError)

# lua rate Limiter
_CONSUME_REQUEST = """
for i, key in ipairs(KEYS) do
    local count = tonumber(redis.call("GET", key) or "0")
    if count >= tonumber(ARGV[2 * i - 1]) then
        return 0
    end
end
for i, key in ipairs(KEYS) do
    if redis.call("INCR", key) == 1 then
        redis.call("EXPIRE", key, ARGV[2 * i])
    end
end
return 1
"""


_CONSUME_REQUEST_SHA = hashlib.sha1(_CONSUME_REQUEST.encode()).hexdigest()


class CommentGuardForbidden(Exception):
    pass


class CommentGuardRateLimited(Exception):
    pass


class CommentGuardUnavailable(Exception):
    pass


class CommentGuard:
    BLOCK_CACHE_TTL = 60

    @staticmethod
    def _digest(purpose: str, value: str, *, secret: str | None = None) -> str:
        return salted_hmac(
            f"blog-comment-{purpose}-v1",
            value,
            secret=secret,
            algorithm="sha256",
        ).hexdigest()

    @classmethod
    def _ip_hash_secret(cls) -> str:
        secret = getattr(settings, "COMMENT_IP_HASH_KEY", "")
        if not secret:
            raise ImproperlyConfigured("COMMENT_IP_HASH_KEY must not be empty")
        return secret

    @classmethod
    def build_subject(cls, ip: str) -> AnonymousSubject:
        addr = normalize_ip(ipaddress.ip_address(ip.strip()))
        if isinstance(addr, ipaddress.IPv6Address) and addr.scope_id is not None:
            addr = ipaddress.IPv6Address(int(addr))

        subject_prefix, network_prefix = (32, 24) if addr.version == 4 else (64, 48)
        ip_bucket = str(
            ipaddress.ip_network((addr, subject_prefix), strict=False),
        )
        network_bucket = str(
            ipaddress.ip_network((addr, network_prefix), strict=False),
        )
        return AnonymousSubject(
            ip_bucket=ip_bucket,
            network_bucket=network_bucket,
            ip_hash=cls._digest("ip", ip_bucket, secret=cls._ip_hash_secret()),
        )

    @staticmethod
    @sync_to_async(thread_sensitive=False)
    def _cache_get(key: str):
        return cache.get(key)

    @staticmethod
    @sync_to_async(thread_sensitive=False)
    def _cache_set(key: str, value: bool, timeout: int) -> None:
        cache.set(key, value, timeout=timeout)

    @classmethod
    async def is_blocked(cls, ip_hash: str) -> bool:
        cache_key = CommentBlock.cache_key(ip_hash)
        try:
            cached = await cls._cache_get(cache_key)
            if isinstance(cached, bool):
                return cached

            block = (
                await CommentBlock.objects.filter(ip_hash=ip_hash)
                .only("expires_at")
                .afirst()
            )
            ttl = cls.BLOCK_CACHE_TTL
            blocked = block is not None
            if block is not None and block.expires_at is not None:
                remaining = (block.expires_at - timezone.now()).total_seconds()
                blocked = remaining > 0
                if blocked:
                    ttl = min(ttl, int(remaining))
            if ttl > 0:
                await cls._cache_set(cache_key, blocked, timeout=ttl)
            return blocked
        except (*_CACHE_ERRORS, DBError) as exc:
            raise CommentGuardUnavailable("Block lookup unavailable") from exc

    @classmethod
    def _rate_limit_key(
        cls,
        subject: AnonymousSubject,
        action: CommentAction,
        rule: RateLimitRule,
    ) -> str:
        bucket = (
            subject.ip_bucket if rule.scope == "subject" else subject.network_bucket
        )
        digest = cls._digest(f"rate-{action}-{rule.scope}", bucket)
        return f"comment:anon:request:{action}:{rule.scope}:{rule.window}:{digest}"

    @classmethod
    @sync_to_async(thread_sensitive=False)  # django-redis is sync
    def check_rate_limit(
        cls,
        subject: AnonymousSubject,
        action: CommentAction,
    ) -> None:
        rules = RATE_LIMIT_RULES.get(action)
        if rules is None:
            raise ValueError(f"Unsupported comment action: {action}")

        keys = []
        args = []
        for rule in rules:
            keys.append(cache.make_key(cls._rate_limit_key(subject, action, rule)))
            args.extend((rule.limit, rule.window))

        try:
            conn = get_redis_connection()
            try:
                allowed = conn.evalsha(_CONSUME_REQUEST_SHA, len(keys), *keys, *args)
            except NoScriptError:
                allowed = conn.eval(_CONSUME_REQUEST, len(keys), *keys, *args)
        except _CACHE_ERRORS as exc:
            raise CommentGuardUnavailable("Rate limit backend unavailable") from exc
        if not allowed:
            raise CommentGuardRateLimited(f"Rate limit exceeded for {action}")

    @classmethod
    async def check(
        cls,
        request: HttpRequest,
        action: CommentAction,
    ) -> AnonymousSubject:
        ip = get_client_ip(request)
        if ip is None:
            raise CommentGuardForbidden

        subject = cls.build_subject(ip)
        if await cls.is_blocked(subject.ip_hash):
            raise CommentGuardForbidden
        await cls.check_rate_limit(subject, action)

        return subject
