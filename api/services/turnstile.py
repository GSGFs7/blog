import hashlib
import logging

import httpx2
from django.core.cache import cache

logger = logging.getLogger(__name__)


class TurnstileUnavailable(Exception):
    pass


class Turnstile:
    ACTION = "comment_submit"
    SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
    TOKEN_TTL = 300

    @classmethod
    def _cache_key(cls, token: str) -> str:
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        return f"comment_turnstile:used:{digest}"

    @classmethod
    async def verify(
        cls,
        token: str,
        hostnames: list[str],
        *,
        secret: str,
        remoteip: str | None = None,
    ) -> bool:
        allowed_hostnames = {h.strip().lower() for h in hostnames if h.strip()}
        if not secret or not allowed_hostnames:
            raise TurnstileUnavailable

        payload = {"secret": secret, "response": token}
        if remoteip:
            payload["remoteip"] = remoteip

        try:
            async with httpx2.AsyncClient(timeout=5) as client:
                response = await client.post(cls.SITEVERIFY_URL, data=payload)
                response.raise_for_status()
                result = response.json()
        except (httpx2.HTTPError, ValueError) as exc:
            logger.warning("Turnstile siteverify request failed: %s", exc)
            raise TurnstileUnavailable from exc

        if not isinstance(result, dict) or type(result.get("success")) is not bool:
            raise TurnstileUnavailable

        errors = result.get("error-codes", [])
        if isinstance(errors, list) and "internal-error" in errors:
            raise TurnstileUnavailable

        hostname = result.get("hostname")
        return (
            result["success"]
            and result.get("action") == cls.ACTION
            and isinstance(hostname, str)
            and hostname.strip().lower() in allowed_hostnames
        )

    @classmethod
    async def is_consumed(cls, token: str) -> bool:
        return await cache.ahas_key(cls._cache_key(token))

    @classmethod
    async def consume(cls, token: str) -> bool:
        return await cache.aadd(cls._cache_key(token), 1, timeout=cls.TOKEN_TTL)
