from functools import wraps
from typing import Callable

from django.core.cache import cache
from django.http import HttpRequest
from ninja import Status

from core.inspect import is_async
from core.request import get_client_ip

__all__ = ["ais_rate_limited", "is_rate_limited", "rate_limit"]


def _generate_cache_key(key_prefix: str, subject: str) -> str:
    return f"rate_limit:{key_prefix}:{subject}"


def is_rate_limited(
    key_prefix: str,
    subject: str,
    max_requests: int,
    window: int,
) -> bool:
    cache_key = _generate_cache_key(key_prefix, subject)
    cache.add(cache_key, 0, timeout=window)
    return cache.incr(cache_key) > max_requests


async def ais_rate_limited(
    key_prefix: str,
    subject: str,
    max_requests: int,
    window: int,
) -> bool:
    cache_key = _generate_cache_key(key_prefix, subject)
    await cache.aadd(cache_key, 0, timeout=window)
    return await cache.aincr(cache_key) > max_requests


def rate_limit(key_prefix: str, max_requests: int, window: int):
    def decorator(func: Callable):
        @wraps(func)
        async def async_wrapper(request: HttpRequest, *args, **kwargs):
            # get ip
            client_ip = get_client_ip(request)
            if client_ip is None:
                return await func(request, *args, **kwargs)

            if await ais_rate_limited(key_prefix, client_ip, max_requests, window):
                return Status(429, {"message": "Too many request"})

            # run the raw func
            return await func(request, *args, **kwargs)

        @wraps(func)
        def sync_wrapper(request: HttpRequest, *args, **kwargs):
            # get ip
            client_ip = get_client_ip(request)
            if client_ip is None:
                return func(request, *args, **kwargs)

            if is_rate_limited(key_prefix, client_ip, max_requests, window):
                return Status(429, {"message": "Too many request"})

            # run the raw func
            return func(request, *args, **kwargs)

        if is_async(func):
            return async_wrapper
        return sync_wrapper

    return decorator
