import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.base_user import AbstractBaseUser
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, transaction
from django.http import Http404, HttpRequest
from django.utils import timezone

from accounts.models import PasskeyDevice
from accounts.services.login_flow import (
    PASSKEY_LOGIN_SESSION_KEY,
    PASSKEY_REGISTER_AUTH_SESSION_KEY,
    PASSKEY_REGISTER_CHALLENGE_SESSION_KEY,
)
from accounts.services.redirects import safe_next_url
from accounts.services.webauthn import (
    WebAuthnError,
    WebAuthnRelyingParty,
    b64url_decode,
    b64url_encode,
)


def passkeys_enabled() -> bool:
    return settings.DEBUG or bool(
        settings.WEBAUTHN_RP_ID and any(settings.WEBAUTHN_EXPECTED_ORIGINS)
    )


def require_passkeys() -> None:
    if not passkeys_enabled():
        raise Http404


@dataclass(frozen=True, slots=True)
class PasskeyAuthResult:
    device: PasskeyDevice
    destination: str


class PasskeyService:
    MAX_NAME_LENGTH = 64

    def __init__(self, request: HttpRequest) -> None:
        self.request = request

    @property
    def rp_id(self) -> str:
        if settings.WEBAUTHN_RP_ID:
            return settings.WEBAUTHN_RP_ID.strip()
        if not settings.DEBUG:
            raise ImproperlyConfigured(
                "WEBAUTHN_RP_ID must be configured when DEBUG is False."
            )
        hostname = urlsplit(f"//{self.request.get_host()}").hostname
        if not hostname:
            raise ImproperlyConfigured("Unable to determine WebAuthn RP ID.")
        return hostname

    @property
    def expected_origins(self) -> list[str]:
        origins = [
            origin.strip().rstrip("/")
            for origin in settings.WEBAUTHN_EXPECTED_ORIGINS
            if origin.strip().rstrip("/")
        ]
        if origins:
            return origins
        if not settings.DEBUG:
            raise ImproperlyConfigured(
                "WEBAUTHN_EXPECTED_ORIGINS must be configured when DEBUG is False."
            )
        return [f"{self.request.scheme}://{self.request.get_host()}"]

    @property
    def relying_party(self) -> WebAuthnRelyingParty:
        return WebAuthnRelyingParty(
            rp_id=self.rp_id,
            rp_name=settings.WEBAUTHN_RP_NAME,
            expected_origins=tuple(self.expected_origins),
            timeout_ms=settings.WEBAUTHN_CHALLENGE_TTL * 1000,
            require_user_verification=True,
        )

    @staticmethod
    def _user_handle(user: AbstractBaseUser) -> bytes:
        return str(user.pk).encode("utf-8")

    @staticmethod
    def _is_expired(created_at: int, ttl: int) -> bool:
        now = int(time.time())
        return created_at > now or now - created_at > ttl

    @staticmethod
    def _store_challenge(challenge: bytes) -> str:
        encoded = b64url_encode(challenge)
        cache.set(
            f"accounts:passkey:challenge:{encoded}",
            True,
            timeout=settings.WEBAUTHN_CHALLENGE_TTL,
        )
        return encoded

    def _pop_challenge(
        self,
        session_key: str,
        *,
        user: AbstractBaseUser | None = None,
        expired_message: str,
        invalid_message: str,
    ) -> tuple[bytes, dict[str, Any]]:
        data = self.request.session.pop(session_key, None)
        if not isinstance(data, dict):
            raise WebAuthnError(expired_message)

        try:
            created_at = int(data["created_at"])
            challenge = b64url_decode(data["challenge"])
            matches_user = user is None or data["user_id"] == str(user.pk)
        except KeyError, TypeError, ValueError:
            raise WebAuthnError(invalid_message)

        if not matches_user or self._is_expired(
            created_at,
            settings.WEBAUTHN_CHALLENGE_TTL,
        ):
            raise WebAuthnError(expired_message)

        if not cache.delete(f"accounts:passkey:challenge:{data['challenge']}"):
            raise WebAuthnError(expired_message)

        return challenge, data

    def start_register_auth(self, user: AbstractBaseUser) -> None:
        self.request.session[PASSKEY_REGISTER_AUTH_SESSION_KEY] = {
            "user_id": str(user.pk),
            "created_at": int(time.time()),
        }

    def has_register_auth(self, user: AbstractBaseUser) -> bool:
        data = self.request.session.get(PASSKEY_REGISTER_AUTH_SESSION_KEY)
        if not isinstance(data, dict):
            return False

        try:
            created_at = int(data["created_at"])
            matches_user = data["user_id"] == str(user.pk)
        except KeyError, TypeError, ValueError:
            self.clear_register_auth()
            return False

        if not matches_user or self._is_expired(
            created_at,
            settings.TWO_FACTOR_PREAUTH_TTL,
        ):
            self.clear_register_auth()
            return False
        return True

    def clear_register_auth(self) -> None:
        self.request.session.pop(PASSKEY_REGISTER_AUTH_SESSION_KEY, None)
        self.request.session.pop(PASSKEY_REGISTER_CHALLENGE_SESSION_KEY, None)

    def begin_registration(self, user: AbstractBaseUser) -> dict[str, Any]:
        existing_ids = [
            bytes(cred_id)
            for cred_id in PasskeyDevice.objects.filter(
                user=user,
                confirmed=True,
            ).values_list("credential_id", flat=True)
        ]
        display_name = (
            user.get_full_name() if hasattr(user, "get_full_name") else ""
        ) or user.get_username()

        challenge, options = self.relying_party.generate_registration_options(
            user_id=self._user_handle(user),
            user_name=user.get_username(),
            user_display_name=display_name,
            exclude_credential_ids=existing_ids,
        )
        self.request.session[PASSKEY_REGISTER_CHALLENGE_SESSION_KEY] = {
            "user_id": str(user.pk),
            "challenge": self._store_challenge(challenge),
            "created_at": int(time.time()),
        }
        return options

    def complete_registration(
        self,
        user: AbstractBaseUser,
        credential: dict[str, Any],
        name: str,
    ) -> PasskeyDevice:
        challenge, _ = self._pop_challenge(
            PASSKEY_REGISTER_CHALLENGE_SESSION_KEY,
            user=user,
            expired_message="Registration session expired. Please try again.",
            invalid_message="Invalid registration session.",
        )

        verified = self.relying_party.verify_registration(
            credential=credential,
            expected_challenge=challenge,
        )

        cleaned_name = name.strip()[: self.MAX_NAME_LENGTH] or "Passkey"
        try:
            device = PasskeyDevice.objects.create(
                user=user,
                name=cleaned_name,
                confirmed=True,
                credential_id=verified.credential_id,
                public_key=verified.public_key,
                sign_count=verified.sign_count,
                transports=verified.transports,
                aaguid=verified.aaguid,
                backup_eligible=verified.backup_eligible,
                backup_state=verified.backup_state,
            )
        except IntegrityError as exc:
            raise WebAuthnError("This passkey is already registered.") from exc

        self.clear_register_auth()
        return device

    def begin_authentication(self, next_url: str | None) -> dict[str, Any]:
        challenge, options = self.relying_party.generate_authentication_options()
        self.request.session[PASSKEY_LOGIN_SESSION_KEY] = {
            "challenge": self._store_challenge(challenge),
            "created_at": int(time.time()),
            "next": safe_next_url(self.request, next_url),
        }
        return options

    def complete_authentication(
        self,
        credential: dict[str, Any],
    ) -> PasskeyAuthResult:
        challenge, data = self._pop_challenge(
            PASSKEY_LOGIN_SESSION_KEY,
            expired_message="Passkey login session expired. Please try again.",
            invalid_message="Invalid passkey login session.",
        )

        if not isinstance(credential, dict):
            raise WebAuthnError("Invalid passkey credential.")

        raw_id_b64 = credential.get("rawId") or credential.get("id")
        if not isinstance(raw_id_b64, str) or not raw_id_b64:
            raise WebAuthnError("Missing passkey credential ID.")

        credential_id = b64url_decode(raw_id_b64)
        destination = safe_next_url(self.request, data.get("next"))

        with transaction.atomic():
            device = (
                PasskeyDevice.objects.select_for_update()
                .select_related("user")
                .filter(credential_id=credential_id, confirmed=True)
                .first()
            )
            if device is None or not device.user.is_active or not device.user.is_staff:
                raise WebAuthnError("Passkey authentication failed.")

            verified = self.relying_party.verify_authentication(
                credential=credential,
                expected_challenge=challenge,
                credential_public_key=bytes(device.public_key),
                credential_current_sign_count=device.sign_count,
                expected_user_handle=self._user_handle(device.user),
            )

            if verified.backup_eligible != device.backup_eligible:
                raise WebAuthnError("Credential backup eligibility changed.")

            device.sign_count = verified.new_sign_count
            device.backup_state = verified.backup_state
            device.last_used_at = timezone.now()
            device.save(
                update_fields=[
                    "sign_count",
                    "backup_state",
                    "last_used_at",
                ]
            )

        return PasskeyAuthResult(device=device, destination=destination)
