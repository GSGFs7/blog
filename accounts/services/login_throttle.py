import logging
from dataclasses import dataclass

from django.conf import settings
from django.core.cache import cache
from django.http.request import HttpRequest

from core.hash import calculate_blake3_hash
from core.request import get_client_ip

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _ThrottleRule:
    key: str
    limit: int


class LoginThrottle:
    def __init__(
        self,
        request: HttpRequest,
        username: str | None = None,
    ) -> None:
        self._rules = self._build_rules(request, username)

    @staticmethod
    def _build_rules(
        request: HttpRequest,
        username: str | None,
    ) -> tuple[_ThrottleRule, ...]:
        rules: list[_ThrottleRule] = []
        if username is not None:
            # be careful when handling usernames
            normalized_username = username.strip().casefold()
            account_key = calculate_blake3_hash(normalized_username.encode())
            rules.append(
                _ThrottleRule(
                    key=f"accounts:login:account:{account_key}",
                    limit=settings.LOGIN_THROTTLE_ACCOUNT_LIMIT,
                )
            )

        # if ip is credible, add to keys
        client_ip = get_client_ip(request)
        if client_ip is not None:
            address_key = calculate_blake3_hash(client_ip.encode())
            rules.append(
                _ThrottleRule(
                    key=f"accounts:login:address:{address_key}",
                    limit=settings.LOGIN_THROTTLE_ADDRESS_LIMIT,
                )
            )
        elif not rules:
            rules.append(
                _ThrottleRule(
                    key="accounts:login:address:unknown",
                    limit=settings.LOGIN_THROTTLE_ADDRESS_LIMIT,
                )
            )
        return tuple(rules)

    def is_locked(self) -> bool:
        if not self._rules:
            return False
        try:
            counts = cache.get_many([rule.key for rule in self._rules])
            return any(counts.get(rule.key, 0) >= rule.limit for rule in self._rules)
        except Exception:
            logger.exception("Unable to read the login throttle cache")
            return False

    def record_failure(self) -> None:
        if not self._rules:
            return
        try:
            for rule in self._rules:
                if not cache.add(rule.key, 1, timeout=settings.LOGIN_THROTTLE_WINDOW):
                    try:
                        cache.incr(rule.key)
                    except ValueError:
                        cache.add(rule.key, 1, timeout=settings.LOGIN_THROTTLE_WINDOW)
        except Exception:
            logger.exception("Unable to update the login throttle cache")

    def reset(self) -> None:
        if not self._rules:
            return
        try:
            cache.delete_many([rule.key for rule in self._rules])
        except Exception:
            logger.exception("Unable to reset the login throttle cache")


def is_passkey_options_rate_limited(request: HttpRequest) -> bool:
    client_ip = get_client_ip(request)
    if client_ip is not None:
        subject = calculate_blake3_hash(client_ip.encode())
    else:
        subject = "unknown"
    key = f"accounts:passkey:options:address:{subject}"
    window = settings.PASSKEY_OPTIONS_THROTTLE_WINDOW
    limit = settings.PASSKEY_OPTIONS_THROTTLE_LIMIT
    try:
        cache.add(key, 0, timeout=window)
        try:
            count = cache.incr(key)
        except ValueError:
            cache.add(key, 1, timeout=window)
            count = 1
        return count > limit
    except Exception:
        logger.exception("Unable to update the passkey options throttle cache")
        return False
