import hashlib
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

    @classmethod
    def _session_binding(cls, session_key: str) -> str:
        # binding PoW challenge to Django session
        return salted_hmac(
            f"{cls.CHALLENGE_SALT}:session",
            session_key,
            secret=None,  # Django's SECRET_KEY
            algorithm="sha256",
        ).hexdigest()

    @classmethod
    def issue_challenge(cls, session_key: str, post_id: int) -> tuple[str, int, int]:
        expires_at = int(time.time()) + cls.CHALLENGE_TTL
        token = signing.dumps(
            {
                "id": secrets.token_hex(16),
                "session": cls._session_binding(session_key),
                "post_id": post_id,
                "difficulty": cls.CHALLENGE_DIFFICULTY,
                "expires_at": expires_at,
            },
            salt=cls.CHALLENGE_SALT,
        )
        return token, cls.CHALLENGE_DIFFICULTY, expires_at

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
        session_key: str,
        post_id: int,
    ) -> tuple[str, int] | None:
        try:
            challenge = signing.loads(
                token,
                salt=cls.CHALLENGE_SALT,
                max_age=cls.CHALLENGE_TTL,
            )
        except signing.BadSignature:
            return None

        expires_at = challenge["expires_at"]
        if (
            expires_at <= time.time()
            or challenge["post_id"] != post_id
            or challenge["session"] != cls._session_binding(session_key)
            or not cls.proof_matches(token, nonce, challenge["difficulty"])
        ):
            return None
        return challenge["id"], expires_at

    @staticmethod
    async def consume_challenge(challenge_id: str, expires_at: int) -> bool:
        ttl = expires_at - int(time.time())
        return ttl > 0 and await cache.aadd(
            f"comment_pow:used:{challenge_id}", 1, timeout=ttl
        )
