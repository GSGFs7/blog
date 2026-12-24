from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa

from .cbor import CBORDecodeError, CBORDecoder

COSE_KTY_OKP = 1
COSE_KTY_EC2 = 2
COSE_KTY_RSA = 3

COSE_ALG_ES256 = -7
COSE_ALG_EDDSA = -8
COSE_ALG_RS256 = -257
SUPPORTED_ALGORITHMS = (COSE_ALG_ES256, COSE_ALG_EDDSA, COSE_ALG_RS256)

COSE_CRV_P256 = 1
COSE_CRV_ED25519 = 6

COSE_LABEL_KTY = 1
COSE_LABEL_ALG = 3
COSE_LABEL_CRV = -1
COSE_LABEL_X = -2
COSE_LABEL_Y = -3
COSE_LABEL_N = -1
COSE_LABEL_E = -2

COSE_RSA_MIN_BITS = 2048
COSE_RSA_MAX_BITS = 8192

type PublicKey = ec.EllipticCurvePublicKey | rsa.RSAPublicKey | ed25519.Ed25519PublicKey


def _is_exact_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class COSEKeyError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class COSEKey:
    algorithm: int
    public_key: PublicKey

    @classmethod
    def from_bytes(cls, cose_key_bytes: bytes) -> COSEKey:
        try:
            key_map = CBORDecoder(cose_key_bytes).decode()
        except CBORDecodeError as exc:
            raise COSEKeyError("Invalid CBOR in COSE public key.") from exc

        if not isinstance(key_map, dict):
            raise COSEKeyError("COSE public key must be a CBOR map.")

        kty = key_map.get(COSE_LABEL_KTY)
        alg = key_map.get(COSE_LABEL_ALG)
        if not (_is_exact_int(kty) and _is_exact_int(alg)):
            raise COSEKeyError("Unsupported COSE key type or algorithm.")
        if kty == COSE_KTY_EC2 and alg == COSE_ALG_ES256:
            return cls(algorithm=alg, public_key=cls._parse_ec2_p256(key_map))
        if kty == COSE_KTY_OKP and alg == COSE_ALG_EDDSA:
            return cls(algorithm=alg, public_key=cls._parse_ed25519(key_map))
        if kty == COSE_KTY_RSA and alg == COSE_ALG_RS256:
            return cls(algorithm=alg, public_key=cls._parse_rsa(key_map))

        raise COSEKeyError("Unsupported COSE key type or algorithm.")

    def verify(self, signature: bytes, data: bytes) -> None:
        try:
            if self.algorithm == COSE_ALG_ES256 and isinstance(
                self.public_key, ec.EllipticCurvePublicKey
            ):
                self.public_key.verify(signature, data, ec.ECDSA(hashes.SHA256()))
                return
            if self.algorithm == COSE_ALG_EDDSA and isinstance(
                self.public_key, ed25519.Ed25519PublicKey
            ):
                self.public_key.verify(signature, data)
                return
            if self.algorithm == COSE_ALG_RS256 and isinstance(
                self.public_key, rsa.RSAPublicKey
            ):
                self.public_key.verify(
                    signature,
                    data,
                    padding.PKCS1v15(),
                    hashes.SHA256(),
                )
                return
        except (InvalidSignature, ValueError) as exc:
            raise COSEKeyError("Invalid WebAuthn signature.") from exc

        raise COSEKeyError("Unsupported COSE algorithm.")

    @staticmethod
    def _parse_ec2_p256(key_map: dict) -> ec.EllipticCurvePublicKey:
        crv = key_map.get(COSE_LABEL_CRV)
        if not _is_exact_int(crv) or crv != COSE_CRV_P256:
            raise COSEKeyError("Unsupported EC2 curve.")

        x_bytes = key_map.get(COSE_LABEL_X)
        y_bytes = key_map.get(COSE_LABEL_Y)
        if (
            not isinstance(x_bytes, bytes)
            or not isinstance(y_bytes, bytes)
            or len(x_bytes) != 32
            or len(y_bytes) != 32
        ):
            raise COSEKeyError("Invalid EC2 P-256 coordinates.")

        try:
            return ec.EllipticCurvePublicNumbers(
                int.from_bytes(x_bytes, "big"),
                int.from_bytes(y_bytes, "big"),
                ec.SECP256R1(),
            ).public_key()
        except ValueError as exc:
            raise COSEKeyError("Invalid EC2 P-256 public key point.") from exc

    @staticmethod
    def _parse_ed25519(key_map: dict) -> ed25519.Ed25519PublicKey:
        crv = key_map.get(COSE_LABEL_CRV)
        if not _is_exact_int(crv) or crv != COSE_CRV_ED25519:
            raise COSEKeyError("Unsupported OKP curve.")

        x_bytes = key_map.get(COSE_LABEL_X)
        if not isinstance(x_bytes, bytes) or len(x_bytes) != 32:
            raise COSEKeyError("Invalid Ed25519 public key bytes.")

        try:
            return ed25519.Ed25519PublicKey.from_public_bytes(x_bytes)
        except ValueError as exc:
            raise COSEKeyError("Invalid Ed25519 public key.") from exc

    @staticmethod
    def _parse_rsa(key_map: dict) -> rsa.RSAPublicKey:
        n_bytes = key_map.get(COSE_LABEL_N)
        e_bytes = key_map.get(COSE_LABEL_E)
        if (
            not isinstance(n_bytes, bytes)
            or not isinstance(e_bytes, bytes)
            or not n_bytes
            or not e_bytes
        ):
            raise COSEKeyError("Invalid RSA public key parameters.")

        n = int.from_bytes(n_bytes, "big")
        e = int.from_bytes(e_bytes, "big")
        if (
            n.bit_length() < COSE_RSA_MIN_BITS
            or n.bit_length() > COSE_RSA_MAX_BITS
            or e < 3
            or e % 2 == 0
        ):
            raise COSEKeyError("RSA public key does not meet security requirements.")

        try:
            return rsa.RSAPublicNumbers(e, n).public_key()
        except ValueError as exc:
            raise COSEKeyError("Invalid RSA public key.") from exc
