import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
import struct
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from .cbor import CBORDecodeError, CBORDecoder
from .cose import SUPPORTED_ALGORITHMS, COSEKey, COSEKeyError

FLAG_UP = 0x01
FLAG_UV = 0x04
FLAG_BE = 0x08
FLAG_BS = 0x10
FLAG_AT = 0x40
FLAG_ED = 0x80

VALID_TRANSPORTS = frozenset(
    {"usb", "nfc", "ble", "smart-card", "hybrid", "internal"},
)
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]*$")


class WebAuthnError(ValueError):
    pass


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    if not isinstance(value, str) or not _B64URL_RE.fullmatch(value):
        raise WebAuthnError("Invalid base64url string.")
    padding_len = (-len(value)) % 4
    if padding_len == 3:
        raise WebAuthnError("Invalid base64url length.")
    try:
        return base64.urlsafe_b64decode(value + ("=" * padding_len))
    except (binascii.Error, ValueError) as exc:
        raise WebAuthnError("Failed to decode base64url data.") from exc


@dataclass(frozen=True, slots=True)
class AuthenticatorData:
    rp_id_hash: bytes
    flags: int
    sign_count: int
    aaguid: str = ""
    credential_id: bytes | None = None
    credential_public_key: bytes | None = None

    @property
    def user_present(self) -> bool:
        return bool(self.flags & FLAG_UP)

    @property
    def user_verified(self) -> bool:
        return bool(self.flags & FLAG_UV)

    @property
    def backup_eligible(self) -> bool:
        return bool(self.flags & FLAG_BE)

    @property
    def backup_state(self) -> bool:
        return bool(self.flags & FLAG_BS)

    @property
    def attested_credential_data_included(self) -> bool:
        return bool(self.flags & FLAG_AT)

    @property
    def extensions_included(self) -> bool:
        return bool(self.flags & FLAG_ED)

    @classmethod
    def parse(cls, auth_data: bytes) -> AuthenticatorData:
        if len(auth_data) < 37:
            raise WebAuthnError("Authenticator data is too short.")

        rp_id_hash = auth_data[:32]
        flags = auth_data[32]
        (sign_count,) = struct.unpack(">I", auth_data[33:37])
        offset = 37

        aaguid = ""
        credential_id: bytes | None = None
        credential_public_key: bytes | None = None

        if flags & FLAG_AT:
            if len(auth_data) < offset + 18:
                raise WebAuthnError("Attested credential data is truncated.")

            aaguid = str(uuid.UUID(bytes=auth_data[offset : offset + 16]))
            offset += 16
            (cred_id_len,) = struct.unpack(">H", auth_data[offset : offset + 2])
            offset += 2
            if (
                cred_id_len == 0
                or cred_id_len > 1023
                or len(auth_data) < offset + cred_id_len
            ):
                raise WebAuthnError("Invalid credential ID length.")
            credential_id = auth_data[offset : offset + cred_id_len]
            offset += cred_id_len

            key_start = offset
            try:
                key_decoder = CBORDecoder(auth_data, key_start)
                key_decoder.decode_next()
                offset = key_decoder.offset
            except CBORDecodeError as exc:
                raise WebAuthnError("Invalid COSE public key CBOR.") from exc
            credential_public_key = auth_data[key_start:offset]

        if flags & FLAG_ED:
            try:
                ext_decoder = CBORDecoder(auth_data, offset)
                extensions = ext_decoder.decode_next()
                offset = ext_decoder.offset
            except CBORDecodeError as exc:
                raise WebAuthnError("Invalid authenticator extensions CBOR.") from exc
            if not isinstance(extensions, dict):
                raise WebAuthnError("Authenticator extensions must be a CBOR map.")

        if offset != len(auth_data):
            raise WebAuthnError("Unexpected trailing bytes in authenticator data.")

        return cls(
            rp_id_hash=rp_id_hash,
            flags=flags,
            sign_count=sign_count,
            aaguid=aaguid,
            credential_id=credential_id,
            credential_public_key=credential_public_key,
        )

    def verify(
        self,
        *,
        expected_rp_id: str,
        require_user_verification: bool = True,
    ) -> None:
        expected_rp_id_hash = hashlib.sha256(expected_rp_id.encode("utf-8")).digest()
        if not hmac.compare_digest(self.rp_id_hash, expected_rp_id_hash):
            raise WebAuthnError("RP ID hash mismatch.")

        if not self.user_present:
            raise WebAuthnError("User presence flag is not set.")

        if require_user_verification and not self.user_verified:
            raise WebAuthnError("User verification flag is not set.")

        if self.backup_state and not self.backup_eligible:
            raise WebAuthnError("Invalid backup flags in authenticator data.")


@dataclass(frozen=True, slots=True)
class VerifiedRegistration:
    credential_id: bytes
    public_key: bytes
    sign_count: int
    aaguid: str
    backup_eligible: bool
    backup_state: bool
    transports: list[str]


@dataclass(frozen=True, slots=True)
class VerifiedAuthentication:
    new_sign_count: int
    backup_eligible: bool
    backup_state: bool


@dataclass(frozen=True, slots=True)
class WebAuthnRelyingParty:
    rp_id: str
    rp_name: str = ""
    expected_origins: tuple[str, ...] = ()
    timeout_ms: int = 300_000
    require_user_verification: bool = True

    def generate_registration_options(
        self,
        *,
        user_id: bytes,
        user_name: str,
        user_display_name: str,
        exclude_credential_ids: Iterable[bytes] = (),
    ) -> tuple[bytes, dict[str, Any]]:
        challenge = secrets.token_bytes(32)
        options: dict[str, Any] = {
            "rp": {
                "id": self.rp_id,
                "name": self.rp_name,
            },
            "user": {
                "id": b64url_encode(user_id),
                "name": user_name,
                "displayName": user_display_name,
            },
            "challenge": b64url_encode(challenge),
            "pubKeyCredParams": [
                {"type": "public-key", "alg": alg} for alg in SUPPORTED_ALGORITHMS
            ],
            "timeout": self.timeout_ms,
            "excludeCredentials": [
                {"type": "public-key", "id": b64url_encode(cred_id)}
                for cred_id in exclude_credential_ids
            ],
            "authenticatorSelection": {
                "residentKey": "required",
                "requireResidentKey": True,
                "userVerification": "required",
            },
            "attestation": "none",
        }
        return challenge, options

    def verify_registration(
        self,
        *,
        credential: dict[str, Any],
        expected_challenge: bytes,
    ) -> VerifiedRegistration:
        if not isinstance(credential, dict):
            raise WebAuthnError("Credential payload must be an object.")
        if credential.get("type") != "public-key":
            raise WebAuthnError("Credential type must be 'public-key'.")

        response = credential.get("response")
        if not isinstance(response, dict):
            raise WebAuthnError("Missing credential response.")

        client_data_bytes = b64url_decode(response.get("clientDataJSON", ""))
        attestation_bytes = b64url_decode(response.get("attestationObject", ""))

        self._verify_client_data(
            client_data_bytes=client_data_bytes,
            expected_type="webauthn.create",
            expected_challenge=expected_challenge,
        )

        try:
            attestation_obj = CBORDecoder(attestation_bytes).decode()
        except CBORDecodeError as exc:
            raise WebAuthnError("Invalid attestationObject CBOR.") from exc

        if not isinstance(attestation_obj, dict):
            raise WebAuthnError("attestationObject must be a CBOR map.")

        if attestation_obj.get("fmt") != "none" or attestation_obj.get("attStmt") != {}:
            raise WebAuthnError("Invalid none attestation statement.")

        raw_auth_data = attestation_obj.get("authData")
        if not isinstance(raw_auth_data, bytes):
            raise WebAuthnError("Missing authData in attestationObject.")

        auth_data = AuthenticatorData.parse(raw_auth_data)
        auth_data.verify(
            expected_rp_id=self.rp_id,
            require_user_verification=self.require_user_verification,
        )

        if (
            not auth_data.attested_credential_data_included
            or auth_data.credential_id is None
            or auth_data.credential_public_key is None
        ):
            raise WebAuthnError("Registration response is missing credential data.")

        raw_id_b64 = credential.get("rawId") or credential.get("id")
        if raw_id_b64 is not None:
            raw_id = b64url_decode(raw_id_b64)
            if not hmac.compare_digest(raw_id, auth_data.credential_id):
                raise WebAuthnError("Credential rawId does not match authData.")

        try:
            COSEKey.from_bytes(auth_data.credential_public_key)
        except COSEKeyError as exc:
            raise WebAuthnError(str(exc)) from exc

        raw_transports = response.get("transports") or []
        if not isinstance(raw_transports, list):
            raise WebAuthnError("Invalid transports format.")
        transports = sorted(
            {t for t in raw_transports if isinstance(t, str) and t in VALID_TRANSPORTS}
        )

        return VerifiedRegistration(
            credential_id=auth_data.credential_id,
            public_key=auth_data.credential_public_key,
            sign_count=auth_data.sign_count,
            aaguid=auth_data.aaguid,
            backup_eligible=auth_data.backup_eligible,
            backup_state=auth_data.backup_state,
            transports=transports,
        )

    def generate_authentication_options(
        self,
        *,
        allow_credential_ids: Iterable[bytes] = (),
    ) -> tuple[bytes, dict[str, Any]]:
        challenge = secrets.token_bytes(32)
        options: dict[str, Any] = {
            "challenge": b64url_encode(challenge),
            "rpId": self.rp_id,
            "timeout": self.timeout_ms,
            "userVerification": "required",
        }
        allow_list = [
            {"type": "public-key", "id": b64url_encode(cred_id)}
            for cred_id in allow_credential_ids
        ]
        if allow_list:
            options["allowCredentials"] = allow_list
        return challenge, options

    def verify_authentication(
        self,
        *,
        credential: dict[str, Any],
        expected_challenge: bytes,
        credential_public_key: bytes,
        credential_current_sign_count: int,
        expected_user_handle: bytes,
    ) -> VerifiedAuthentication:
        if not isinstance(credential, dict):
            raise WebAuthnError("Credential payload must be an object.")
        if credential.get("type") != "public-key":
            raise WebAuthnError("Credential type must be 'public-key'.")

        response = credential.get("response")
        if not isinstance(response, dict):
            raise WebAuthnError("Missing assertion response.")

        client_data_bytes = b64url_decode(response.get("clientDataJSON", ""))
        raw_auth_data = b64url_decode(response.get("authenticatorData", ""))
        signature = b64url_decode(response.get("signature", ""))
        if not signature:
            raise WebAuthnError("Missing assertion signature.")

        user_handle = b64url_decode(response.get("userHandle"))
        if not user_handle or not hmac.compare_digest(
            user_handle, expected_user_handle
        ):
            raise WebAuthnError("User handle does not match credential owner.")

        self._verify_client_data(
            client_data_bytes=client_data_bytes,
            expected_type="webauthn.get",
            expected_challenge=expected_challenge,
        )

        auth_data = AuthenticatorData.parse(raw_auth_data)
        if auth_data.attested_credential_data_included:
            raise WebAuthnError(
                "Assertion authenticator data must not include "
                "attested credential data."
            )
        auth_data.verify(
            expected_rp_id=self.rp_id,
            require_user_verification=self.require_user_verification,
        )

        client_data_hash = hashlib.sha256(client_data_bytes).digest()
        signed_data = raw_auth_data + client_data_hash
        try:
            COSEKey.from_bytes(credential_public_key).verify(signature, signed_data)
        except COSEKeyError as exc:
            raise WebAuthnError(str(exc)) from exc

        if (
            auth_data.sign_count > 0 or credential_current_sign_count > 0
        ) and auth_data.sign_count <= credential_current_sign_count:
            raise WebAuthnError("Authenticator sign count did not increase.")

        return VerifiedAuthentication(
            new_sign_count=auth_data.sign_count,
            backup_eligible=auth_data.backup_eligible,
            backup_state=auth_data.backup_state,
        )

    def _verify_client_data(
        self,
        *,
        client_data_bytes: bytes,
        expected_type: str,
        expected_challenge: bytes,
    ) -> dict[str, Any]:
        try:
            client_data = json.loads(client_data_bytes.decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            raise WebAuthnError("Invalid clientDataJSON.") from exc

        if not isinstance(client_data, dict):
            raise WebAuthnError("clientDataJSON must be a JSON object.")

        if client_data.get("type") != expected_type:
            raise WebAuthnError("Unexpected WebAuthn ceremony type.")

        challenge = client_data.get("challenge")
        if (
            not isinstance(challenge, str)
            or not challenge.isascii()
            or not hmac.compare_digest(challenge, b64url_encode(expected_challenge))
        ):
            raise WebAuthnError("Challenge mismatch.")

        origin = client_data.get("origin")
        if not isinstance(origin, str) or origin not in self.expected_origins:
            raise WebAuthnError("Origin is not allowed.")

        if client_data.get("crossOrigin") not in (None, False):
            raise WebAuthnError("Cross-origin WebAuthn requests are not allowed.")

        return client_data
