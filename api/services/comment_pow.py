import hashlib
import hmac
import secrets
import time

from django.core import signing
from django.core.cache import cache
from django.utils.crypto import salted_hmac


class CommentPoW:
    CHALLENGE_TTL = 120
    CHALLENGE_DIFFICULTY = 20
    CHALLENGE_SALT = "blog-comment-pow-v1"
    PROOF_PREFIX = b"blog-comment-pow-v1\x00"

    @staticmethod
    def session_subject(session_key: str) -> str:
        return f"session:{session_key}"

    @staticmethod
    def anonymous_subject(ip_bucket: str) -> str:
        return f"anon:{ip_bucket}"

    @classmethod
    def _subject_binding(cls, subject: str) -> str:
        return salted_hmac(
            f"{cls.CHALLENGE_SALT}:subject",
            subject,
            secret=None,  # Django's SECRET_KEY
            algorithm="sha256",
        ).hexdigest()

    @classmethod
    def issue_challenge(
        cls,
        subject: str,
        post_id: int,
        *,
        difficulty: int | None = None,
    ) -> tuple[str, int, int]:
        if not subject:
            raise ValueError("PoW subject must not be empty")
        target_difficulty = (
            cls.CHALLENGE_DIFFICULTY if difficulty is None else difficulty
        )
        if (
            isinstance(target_difficulty, bool)
            or not isinstance(target_difficulty, int)
            or not 1 <= target_difficulty <= 255
        ):
            raise ValueError("PoW difficulty must be an integer between 1 and 255")

        now = time.time()
        issued_at = int(now * 1000)
        expires_at = int(now) + cls.CHALLENGE_TTL
        token = signing.dumps(
            {
                "id": secrets.token_hex(16),
                "subject": cls._subject_binding(subject),
                "post_id": post_id,
                "difficulty": target_difficulty,
                "issued_at": issued_at,
                "expires_at": expires_at,
            },
            salt=cls.CHALLENGE_SALT,
        )
        return token, target_difficulty, expires_at

    @classmethod
    def proof_matches(cls, token: str, nonce: int, difficulty: int) -> bool:
        digest = hashlib.sha256(
            cls.PROOF_PREFIX + token.encode("ascii") + nonce.to_bytes(4, "big")
        ).digest()
        # check if first 2 bytes are 0x00 (difficulty 16)
        return int.from_bytes(digest, "big") < 1 << (256 - difficulty)

    @classmethod
    def verify_challenge(
        cls,
        token: str,
        nonce: int,
        subject: str,
        post_id: int,
    ) -> tuple[str, int, int] | None:
        if not subject:
            return None
        try:
            challenge = signing.loads(
                token,
                salt=cls.CHALLENGE_SALT,
                max_age=cls.CHALLENGE_TTL,
            )
        except signing.BadSignature:
            return None

        if not isinstance(challenge, dict):
            return None
        try:
            challenge_id = challenge["id"]
            bound_subject = challenge["subject"]
            bound_post_id = challenge["post_id"]
            difficulty = challenge["difficulty"]
            issued_at = challenge["issued_at"]
            expires_at = challenge["expires_at"]
        except KeyError:
            return None

        if (
            not isinstance(challenge_id, str)
            or not isinstance(bound_subject, str)
            or isinstance(difficulty, bool)
            or not isinstance(difficulty, int)
            or not 1 <= difficulty <= 255
            or isinstance(issued_at, bool)
            or not isinstance(issued_at, int)
            or isinstance(expires_at, bool)
            or not isinstance(expires_at, int)
        ):
            return None

        if (
            expires_at <= time.time()
            or bound_post_id != post_id
            or not hmac.compare_digest(bound_subject, cls._subject_binding(subject))
            or not cls.proof_matches(token, nonce, difficulty)
        ):
            return None
        return challenge_id, expires_at, issued_at

    @staticmethod
    async def consume_challenge(challenge_id: str, expires_at: int) -> bool:
        ttl = expires_at - int(time.time())
        return ttl > 0 and await cache.aadd(
            f"comment_pow:used:{challenge_id}", 1, timeout=ttl
        )
