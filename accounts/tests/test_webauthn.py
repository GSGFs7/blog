import hashlib
import json
import struct
import uuid
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa
from django.core.exceptions import ImproperlyConfigured
from django.test import RequestFactory, SimpleTestCase, override_settings

from accounts.services.passkey import PasskeyService
from accounts.services.webauthn import (
    COSE_ALG_EDDSA,
    COSE_ALG_ES256,
    COSE_ALG_RS256,
    AuthenticatorData,
    CBORDecodeError,
    CBORDecoder,
    COSEKey,
    COSEKeyError,
    WebAuthnError,
    WebAuthnRelyingParty,
    b64url_decode,
    b64url_encode,
)
from accounts.services.webauthn.protocol import (
    FLAG_AT,
    FLAG_BE,
    FLAG_BS,
    FLAG_ED,
    FLAG_UP,
    FLAG_UV,
)


def encode_cbor(value) -> bytes:
    if isinstance(value, bool):
        return b"\xf5" if value else b"\xf4"
    if value is None:
        return b"\xf6"
    if isinstance(value, int):
        if value >= 0:
            return _cbor_head(0, value)
        return _cbor_head(1, -1 - value)
    if isinstance(value, bytes):
        return _cbor_head(2, len(value)) + value
    if isinstance(value, str):
        raw = value.encode("utf-8")
        return _cbor_head(3, len(raw)) + raw
    if isinstance(value, list):
        return _cbor_head(4, len(value)) + b"".join(encode_cbor(v) for v in value)
    if isinstance(value, dict):
        return _cbor_head(5, len(value)) + b"".join(
            encode_cbor(k) + encode_cbor(v) for k, v in value.items()
        )
    raise TypeError(f"Unsupported CBOR test type: {type(value)!r}")


def _cbor_head(major: int, argument: int) -> bytes:
    prefix = major << 5
    if argument < 24:
        return bytes([prefix | argument])
    if argument < 0x100:
        return struct.pack(">BB", prefix | 24, argument)
    if argument < 0x10000:
        return struct.pack(">BH", prefix | 25, argument)
    if argument < 0x100000000:
        return struct.pack(">BI", prefix | 26, argument)
    return struct.pack(">BQ", prefix | 27, argument)


def cose_key_for_private_key(private_key) -> bytes:
    public_key = private_key.public_key()
    if isinstance(public_key, ec.EllipticCurvePublicKey):
        numbers = public_key.public_numbers()
        return encode_cbor(
            {
                1: 2,
                3: COSE_ALG_ES256,
                -1: 1,
                -2: numbers.x.to_bytes(32, "big"),
                -3: numbers.y.to_bytes(32, "big"),
            }
        )
    if isinstance(public_key, ed25519.Ed25519PublicKey):
        raw = public_key.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        return encode_cbor(
            {
                1: 1,
                3: COSE_ALG_EDDSA,
                -1: 6,
                -2: raw,
            }
        )
    if isinstance(public_key, rsa.RSAPublicKey):
        numbers = public_key.public_numbers()
        n_bytes = numbers.n.to_bytes((numbers.n.bit_length() + 7) // 8, "big")
        e_bytes = numbers.e.to_bytes((numbers.e.bit_length() + 7) // 8, "big")
        return encode_cbor(
            {
                1: 3,
                3: COSE_ALG_RS256,
                -1: n_bytes,
                -2: e_bytes,
            }
        )
    raise TypeError("Unsupported private key")


def sign_with_private_key(private_key, data: bytes) -> bytes:
    if isinstance(private_key, ec.EllipticCurvePrivateKey):
        return private_key.sign(data, ec.ECDSA(hashes.SHA256()))
    if isinstance(private_key, ed25519.Ed25519PrivateKey):
        return private_key.sign(data)
    if isinstance(private_key, rsa.RSAPrivateKey):
        return private_key.sign(data, padding.PKCS1v15(), hashes.SHA256())
    raise TypeError("Unsupported private key")


def build_registration_credential(
    *,
    private_key,
    challenge: bytes,
    rp_id: str = "example.com",
    origin: str = "https://example.com",
    credential_id: bytes = b"cred-id-0123456789",
    flags: int = FLAG_UP | FLAG_UV | FLAG_BE | FLAG_BS | FLAG_AT,
    sign_count: int = 0,
    extensions: dict | None = None,
    cross_origin: bool | None = None,
    client_data_type: str = "webauthn.create",
    raw_id: bytes | None = None,
) -> dict:
    aaguid = uuid.UUID("11223344-5566-7788-99aa-bbccddeeff00").bytes
    cose_key = cose_key_for_private_key(private_key)
    effective_flags = flags | (FLAG_ED if extensions is not None else 0)
    auth_data = (
        hashlib.sha256(rp_id.encode("utf-8")).digest()
        + bytes([effective_flags])
        + struct.pack(">I", sign_count)
        + aaguid
        + struct.pack(">H", len(credential_id))
        + credential_id
        + cose_key
        + (encode_cbor(extensions) if extensions is not None else b"")
    )
    attestation_obj = encode_cbor(
        {
            "fmt": "none",
            "attStmt": {},
            "authData": auth_data,
        }
    )
    client_data = {
        "type": client_data_type,
        "challenge": b64url_encode(challenge),
        "origin": origin,
    }
    if cross_origin is not None:
        client_data["crossOrigin"] = cross_origin
    client_data_bytes = json.dumps(client_data).encode("utf-8")
    actual_raw_id = credential_id if raw_id is None else raw_id
    return {
        "id": b64url_encode(actual_raw_id),
        "rawId": b64url_encode(actual_raw_id),
        "type": "public-key",
        "response": {
            "clientDataJSON": b64url_encode(client_data_bytes),
            "attestationObject": b64url_encode(attestation_obj),
            "transports": ["internal", "hybrid", "invalid-transport"],
        },
    }


def build_authentication_credential(
    *,
    private_key,
    challenge: bytes,
    rp_id: str = "example.com",
    origin: str = "https://example.com",
    credential_id: bytes = b"cred-id-0123456789",
    flags: int = FLAG_UP | FLAG_UV | FLAG_BE | FLAG_BS,
    sign_count: int = 0,
    user_handle: bytes | None = b"1",
    cross_origin: bool | None = None,
    client_data_type: str = "webauthn.get",
) -> dict:
    auth_data = (
        hashlib.sha256(rp_id.encode("utf-8")).digest()
        + bytes([flags])
        + struct.pack(">I", sign_count)
    )
    client_data = {
        "type": client_data_type,
        "challenge": b64url_encode(challenge),
        "origin": origin,
    }
    if cross_origin is not None:
        client_data["crossOrigin"] = cross_origin
    client_data_bytes = json.dumps(client_data).encode("utf-8")
    signed_data = auth_data + hashlib.sha256(client_data_bytes).digest()
    signature = sign_with_private_key(private_key, signed_data)
    return {
        "id": b64url_encode(credential_id),
        "rawId": b64url_encode(credential_id),
        "type": "public-key",
        "response": {
            "clientDataJSON": b64url_encode(client_data_bytes),
            "authenticatorData": b64url_encode(auth_data),
            "signature": b64url_encode(signature),
            "userHandle": b64url_encode(user_handle)
            if user_handle is not None
            else None,
        },
    }


class CBORDecoderTests(SimpleTestCase):
    def test_decodes_all_supported_major_types(self):
        payload = {
            "uints": [0, 23, 24, 255, 256, 65535, 65536, 2**32 + 7],
            "negints": [-1, -7, -8, -257, -70000],
            "bytes": b"\x00\x01\xff",
            "text": "你好 passkey",
            "bools": [True, False, None],
            -1: "negative-key",
        }
        encoded = encode_cbor(payload)
        self.assertEqual(CBORDecoder(encoded).decode(), payload)

    def test_decode_prefix_returns_exact_next_offset(self):
        first = encode_cbor({1: 2, 3: -7})
        second = encode_cbor({"credProps": {"rk": True}})
        decoder = CBORDecoder(first + second)
        value = decoder.decode_next()
        self.assertEqual(value, {1: 2, 3: -7})
        self.assertEqual(decoder.offset, len(first))
        ext = decoder.decode_next()
        self.assertEqual(ext, {"credProps": {"rk": True}})
        self.assertEqual(decoder.offset, len(first) + len(second))

    def test_rejects_trailing_bytes_duplicate_keys_and_indefinite_length(self):
        with self.assertRaises(CBORDecodeError):
            CBORDecoder(encode_cbor(1) + b"\x00").decode()
        with self.assertRaises(CBORDecodeError):
            # map of 2 entries with duplicate key 1
            CBORDecoder(b"\xa2\x01\x02\x01\x03").decode()
        with self.assertRaises(CBORDecodeError):
            # map with bool key True
            CBORDecoder(b"\xa1\xf5\x01").decode()
        with self.assertRaises(CBORDecodeError):
            # indefinite-length array
            CBORDecoder(b"\x9f\x01\xff").decode()
        with self.assertRaises(CBORDecodeError):
            # excessive nesting
            CBORDecoder(b"\x81" * 25 + b"\x00").decode()


class WebAuthnProtocolTests(SimpleTestCase):
    def setUp(self):
        self.rp = WebAuthnRelyingParty(
            rp_id="example.com",
            rp_name="Test Blog",
            expected_origins=("https://example.com",),
        )

    def test_registration_and_authentication_round_trip_for_all_algorithms(self):
        keys = [
            ("ES256", ec.generate_private_key(ec.SECP256R1())),
            ("EdDSA", ed25519.Ed25519PrivateKey.generate()),
            ("RS256", rsa.generate_private_key(public_exponent=65537, key_size=2048)),
        ]
        for label, private_key in keys:
            with self.subTest(algorithm=label):
                reg_challenge, reg_options = self.rp.generate_registration_options(
                    user_id=b"42",
                    user_name="admin",
                    user_display_name="Admin",
                )
                self.assertEqual(reg_options["attestation"], "none")
                reg_cred = build_registration_credential(
                    private_key=private_key,
                    challenge=reg_challenge,
                    extensions={"credProps": {"rk": True}},
                )
                verified_reg = self.rp.verify_registration(
                    credential=reg_cred,
                    expected_challenge=reg_challenge,
                )
                self.assertEqual(verified_reg.transports, ["hybrid", "internal"])
                self.assertEqual(
                    verified_reg.aaguid,
                    "11223344-5566-7788-99aa-bbccddeeff00",
                )

                auth_challenge, _ = self.rp.generate_authentication_options()
                auth_cred = build_authentication_credential(
                    private_key=private_key,
                    challenge=auth_challenge,
                    sign_count=0,
                    user_handle=b"42",
                )
                verified_auth = self.rp.verify_authentication(
                    credential=auth_cred,
                    expected_challenge=auth_challenge,
                    credential_public_key=verified_reg.public_key,
                    credential_current_sign_count=0,
                    expected_user_handle=b"42",
                )
                self.assertEqual(verified_auth.new_sign_count, 0)

    def test_sign_count_rules_allow_synced_zero_and_reject_rollback(self):
        private_key = ec.generate_private_key(ec.SECP256R1())
        public_key = cose_key_for_private_key(private_key)

        challenge, _ = self.rp.generate_authentication_options()
        cred_5 = build_authentication_credential(
            private_key=private_key,
            challenge=challenge,
            sign_count=5,
        )
        res = self.rp.verify_authentication(
            credential=cred_5,
            expected_challenge=challenge,
            credential_public_key=public_key,
            credential_current_sign_count=0,
            expected_user_handle=b"1",
        )
        self.assertEqual(res.new_sign_count, 5)

        for bad_count in (5, 4, 0):
            with self.subTest(bad_count=bad_count):
                cred_bad = build_authentication_credential(
                    private_key=private_key,
                    challenge=challenge,
                    sign_count=bad_count,
                )
                with self.assertRaises(WebAuthnError):
                    self.rp.verify_authentication(
                        credential=cred_bad,
                        expected_challenge=challenge,
                        credential_public_key=public_key,
                        credential_current_sign_count=5,
                        expected_user_handle=b"1",
                    )

    def test_rejects_invalid_none_attestation(self):
        challenge = b"0" * 32
        credential = build_registration_credential(
            private_key=ed25519.Ed25519PrivateKey.generate(), challenge=challenge
        )
        response = credential["response"]
        attestation = CBORDecoder(b64url_decode(response["attestationObject"])).decode()
        for fields in (
            {"attStmt": {}},
            {"fmt": "none"},
            {"fmt": "packed", "attStmt": {}},
            {"fmt": "none", "attStmt": {"sig": b"unexpected"}},
            {"fmt": "none", "attStmt": []},
        ):
            with self.subTest(fields=fields):
                response["attestationObject"] = b64url_encode(
                    encode_cbor({"authData": attestation["authData"], **fields})
                )
                with self.assertRaisesMessage(
                    WebAuthnError, "Invalid none attestation"
                ):
                    self.rp.verify_registration(
                        credential=credential, expected_challenge=challenge
                    )

    def test_wraps_client_data_json_parser_errors(self):
        challenge = b"0" * 32
        credential = build_registration_credential(
            private_key=ed25519.Ed25519PrivateKey.generate(), challenge=challenge
        )
        for error in (ValueError, RecursionError):
            with (
                self.subTest(error=error),
                patch.object(json, "loads", side_effect=error),
            ):
                with self.assertRaisesMessage(WebAuthnError, "Invalid clientDataJSON"):
                    self.rp.verify_registration(
                        credential=credential, expected_challenge=challenge
                    )

    def test_rejects_non_ascii_challenge(self):
        private_key = ec.generate_private_key(ec.SECP256R1())
        challenge, _ = self.rp.generate_authentication_options()
        credential = build_authentication_credential(
            private_key=private_key, challenge=challenge
        )
        response = credential["response"]
        client_data = json.loads(b64url_decode(response["clientDataJSON"]))
        client_data["challenge"] = "非法"
        response["clientDataJSON"] = b64url_encode(json.dumps(client_data).encode())
        with self.assertRaisesMessage(WebAuthnError, "Challenge mismatch"):
            self.rp.verify_authentication(
                credential=credential,
                expected_challenge=challenge,
                credential_public_key=cose_key_for_private_key(private_key),
                credential_current_sign_count=0,
                expected_user_handle=b"1",
            )

    def test_rejects_security_invariant_violations(self):
        private_key = ec.generate_private_key(ec.SECP256R1())
        public_key = cose_key_for_private_key(private_key)
        challenge = b"0" * 32

        bad_cases = [
            {"origin": "https://evil.example"},
            {"rp_id": "evil.example"},
            {"cross_origin": True},
            {"cross_origin": "true"},
            {"client_data_type": "webauthn.create"},
            {"flags": FLAG_UV},  # missing UP
            {"flags": FLAG_UP},  # missing UV
            {"flags": FLAG_UP | FLAG_UV | FLAG_BS},  # BS without BE
            {"user_handle": b"999"},
            {"user_handle": None},
            {"user_handle": b""},
        ]
        for overrides in bad_cases:
            with self.subTest(overrides=overrides):
                cred = build_authentication_credential(
                    private_key=private_key,
                    challenge=challenge,
                    **overrides,
                )
                with self.assertRaises(WebAuthnError):
                    self.rp.verify_authentication(
                        credential=cred,
                        expected_challenge=challenge,
                        credential_public_key=public_key,
                        credential_current_sign_count=0,
                        expected_user_handle=b"1",
                    )

        tampered = build_authentication_credential(
            private_key=private_key,
            challenge=challenge,
        )
        sig_bytes = bytearray(b64url_decode(tampered["response"]["signature"]))
        sig_bytes[-1] ^= 0xFF
        tampered["response"]["signature"] = b64url_encode(bytes(sig_bytes))
        with self.assertRaises(WebAuthnError):
            self.rp.verify_authentication(
                credential=tampered,
                expected_challenge=challenge,
                credential_public_key=public_key,
                credential_current_sign_count=0,
                expected_user_handle=b"1",
            )

        at_auth_data = (
            hashlib.sha256(b"example.com").digest()
            + bytes([FLAG_UP | FLAG_UV | FLAG_AT])
            + struct.pack(">I", 0)
            + uuid.UUID("11223344-5566-7788-99aa-bbccddeeff00").bytes
            + struct.pack(">H", 4)
            + b"cred"
            + public_key
        )
        client_data_bytes = json.dumps(
            {
                "type": "webauthn.get",
                "challenge": b64url_encode(challenge),
                "origin": "https://example.com",
            }
        ).encode("utf-8")
        at_sig = sign_with_private_key(
            private_key,
            at_auth_data + hashlib.sha256(client_data_bytes).digest(),
        )
        at_cred = {
            "id": b64url_encode(b"cred"),
            "rawId": b64url_encode(b"cred"),
            "type": "public-key",
            "response": {
                "clientDataJSON": b64url_encode(client_data_bytes),
                "authenticatorData": b64url_encode(at_auth_data),
                "signature": b64url_encode(at_sig),
                "userHandle": b64url_encode(b"1"),
            },
        }
        with self.assertRaises(WebAuthnError):
            self.rp.verify_authentication(
                credential=at_cred,
                expected_challenge=challenge,
                credential_public_key=public_key,
                credential_current_sign_count=0,
                expected_user_handle=b"1",
            )

    def test_rejects_weak_oversized_bool_cose_keys_and_trailing_auth_data(self):
        weak_rsa = rsa.generate_private_key(public_exponent=65537, key_size=1024)
        with self.assertRaises(COSEKeyError):
            COSEKey.from_bytes(cose_key_for_private_key(weak_rsa))

        oversized_rsa = encode_cbor(
            {
                1: 3,
                3: COSE_ALG_RS256,
                -1: b"\x80" + (b"\x00" * 1024),  # 8200-bit modulus
                -2: b"\x01\x00\x01",
            }
        )
        with self.assertRaises(COSEKeyError):
            COSEKey.from_bytes(oversized_rsa)

        bool_kty = encode_cbor(
            {
                1: True,
                3: COSE_ALG_EDDSA,
                -1: 6,
                -2: b"\x00" * 32,
            }
        )
        with self.assertRaises(COSEKeyError):
            COSEKey.from_bytes(bool_kty)

        bool_crv = encode_cbor(
            {
                1: 2,
                3: COSE_ALG_ES256,
                -1: True,
                -2: b"\x01" * 32,
                -3: b"\x02" * 32,
            }
        )
        with self.assertRaises(COSEKeyError):
            COSEKey.from_bytes(bool_crv)

        raw_auth = (
            hashlib.sha256(b"example.com").digest()
            + bytes([FLAG_UP])
            + b"\x00\x00\x00\x01EXTRA"
        )
        with self.assertRaises(WebAuthnError):
            AuthenticatorData.parse(raw_auth)


class PasskeyServiceConfigTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    @override_settings(
        DEBUG=False,
        ALLOWED_HOSTS=["*"],
        WEBAUTHN_RP_ID=None,
        WEBAUTHN_EXPECTED_ORIGINS=[],
    )
    def test_requires_explicit_config_when_debug_is_false(self):
        request = self.factory.post(
            "/login/admin/passkey/options", HTTP_HOST="evil.example"
        )
        service = PasskeyService(request)

        with self.assertRaises(ImproperlyConfigured):
            _ = service.rp_id
        with self.assertRaises(ImproperlyConfigured):
            _ = service.expected_origins

    @override_settings(
        DEBUG=False,
        WEBAUTHN_RP_ID=" gsgfs.moe ",
        WEBAUTHN_EXPECTED_ORIGINS=[
            "https://gsgfs.moe/",
            " https://admin.gsgfs.moe/// ",
        ],
    )
    def test_normalizes_configured_rp_id_and_origins(self):
        request = self.factory.post(
            "/login/admin/passkey/options", HTTP_HOST="gsgfs.moe"
        )
        service = PasskeyService(request)

        self.assertEqual(service.rp_id, "gsgfs.moe")
        self.assertEqual(
            service.expected_origins,
            ["https://gsgfs.moe", "https://admin.gsgfs.moe"],
        )

    @override_settings(
        DEBUG=True,
        ALLOWED_HOSTS=["*"],
        WEBAUTHN_RP_ID=None,
        WEBAUTHN_EXPECTED_ORIGINS=[],
    )
    def test_allows_request_fallback_in_debug_including_ipv6_host(self):
        request = self.factory.post(
            "/login/admin/passkey/options", HTTP_HOST="[::1]:8000"
        )
        service = PasskeyService(request)

        self.assertEqual(service.rp_id, "::1")
        self.assertEqual(service.expected_origins, ["http://[::1]:8000"])
