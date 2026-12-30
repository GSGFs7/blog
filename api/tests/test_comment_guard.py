import asyncio
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from io import StringIO
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.core.management import CommandError, call_command
from django.db import DatabaseError, InterfaceError
from django.test import SimpleTestCase, TestCase, override_settings
from django.test.client import RequestFactory
from django_redis import get_redis_connection
from redis.exceptions import NoScriptError, RedisError

from api.models import Comment, CommentBlock, Post
from api.services.comment.guard import (
    RATE_LIMIT_RULES,
    CommentGuard,
    CommentGuardForbidden,
    CommentGuardRateLimited,
    CommentGuardUnavailable,
)

LOCMEM_CACHE = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "comment-guard-tests",
    }
}


class CommentGuardUnitTest(SimpleTestCase):
    def test_build_subject_normalizes_ipv4_mapped_and_nat64(self):
        base = CommentGuard.build_subject("198.51.100.42")
        for raw in (
            " 198.51.100.42 ",
            "::ffff:198.51.100.42",
            "64:ff9b::198.51.100.42",
            "64:ff9b::198.51.100.42%eth0",
            "::ffff:0:198.51.100.42",
        ):
            with self.subTest(raw=raw):
                self.assertEqual(CommentGuard.build_subject(raw), base)

    def test_ipv6_buckets_and_distinct_digests(self):
        subject = CommentGuard.build_subject("2001:db8:abcd:1234::1")
        self.assertEqual(subject, CommentGuard.build_subject("2001:db8:abcd:1234::2"))
        self.assertEqual(
            subject, CommentGuard.build_subject("2001:db8:abcd:1234::1%eth0")
        )
        other = CommentGuard.build_subject("2001:db8:abcd:1235::1")
        self.assertNotEqual(subject.ip_hash, other.ip_hash)
        self.assertEqual(subject.network_bucket, other.network_bucket)
        self.assertNotEqual(
            subject.network_bucket,
            CommentGuard.build_subject("2001:db8:abce::1").network_bucket,
        )
        digests = {subject.ip_hash}
        for action, rules in RATE_LIMIT_RULES.items():
            for rule in rules:
                key = CommentGuard._rate_limit_key(subject, action, rule)
                self.assertNotIn("2001:db8", key)
                digests.add(key.rsplit(":", 1)[1])
        self.assertEqual(len(digests), 4)

    def test_ip_hash_uses_dedicated_key_independent_of_secret_key(self):
        rule = RATE_LIMIT_RULES["submit"][0]
        with override_settings(
            SECRET_KEY="secret-a",
            COMMENT_IP_HASH_KEY="ip-key-a",
        ):
            subject_a = CommentGuard.build_subject("198.51.100.42")
            rate_key_a = CommentGuard._rate_limit_key(subject_a, "submit", rule)

        with override_settings(
            SECRET_KEY="secret-b",
            COMMENT_IP_HASH_KEY="ip-key-a",
        ):
            subject_b = CommentGuard.build_subject("198.51.100.42")
            rate_key_b = CommentGuard._rate_limit_key(subject_b, "submit", rule)

        self.assertEqual(subject_a.ip_hash, subject_b.ip_hash)
        self.assertNotEqual(rate_key_a, rate_key_b)

        with override_settings(
            SECRET_KEY="secret-b",
            COMMENT_IP_HASH_KEY="ip-key-b",
        ):
            subject_c = CommentGuard.build_subject("198.51.100.42")
            rate_key_c = CommentGuard._rate_limit_key(subject_c, "submit", rule)

        self.assertNotEqual(subject_b.ip_hash, subject_c.ip_hash)
        self.assertEqual(rate_key_b, rate_key_c)

        with override_settings(COMMENT_IP_HASH_KEY=""):
            with self.assertRaises(ImproperlyConfigured):
                CommentGuard.build_subject("198.51.100.42")

    async def test_rate_limit_redis_failure(self):
        subject = CommentGuard.build_subject("192.0.2.1")
        with patch(
            "api.services.comment.guard.get_redis_connection", side_effect=RedisError
        ):
            with self.assertRaises(CommentGuardUnavailable):
                await CommentGuard.check_rate_limit(subject, "submit")

        conn = MagicMock()
        conn.evalsha.side_effect = RedisError
        with patch(
            "api.services.comment.guard.get_redis_connection", return_value=conn
        ):
            with self.assertRaises(CommentGuardUnavailable):
                await CommentGuard.check_rate_limit(subject, "submit")
        conn.eval.assert_not_called()

    async def test_rate_limit_evalsha_noscript_fallback(self):
        subject = CommentGuard.build_subject("192.0.2.1")

        conn = MagicMock()
        conn.evalsha.side_effect = NoScriptError
        conn.eval.return_value = 1
        with patch(
            "api.services.comment.guard.get_redis_connection", return_value=conn
        ):
            await CommentGuard.check_rate_limit(subject, "challenge")
        conn.evalsha.assert_called_once()
        conn.eval.assert_called_once()

        conn.reset_mock()
        conn.evalsha.side_effect = NoScriptError
        conn.eval.return_value = 0
        with patch(
            "api.services.comment.guard.get_redis_connection", return_value=conn
        ):
            with self.assertRaises(CommentGuardRateLimited):
                await CommentGuard.check_rate_limit(subject, "challenge")
        conn.eval.assert_called_once()

        conn.reset_mock()
        conn.evalsha.side_effect = NoScriptError
        conn.eval.side_effect = RedisError
        with patch(
            "api.services.comment.guard.get_redis_connection", return_value=conn
        ):
            with self.assertRaises(CommentGuardUnavailable):
                await CommentGuard.check_rate_limit(subject, "challenge")
        conn.eval.assert_called_once()


class CommentGuardRedisTest(SimpleTestCase):
    def setUp(self):
        config = {
            **settings.CACHES["default"],
            "KEY_PREFIX": f"guard-test-{uuid4().hex}",
        }
        self.enterContext(override_settings(CACHES={"default": config}))
        self.redis = get_redis_connection()
        self.subject = self.make_subject("192.0.2.1")

    def make_subject(self, ip):
        subject = CommentGuard.build_subject(ip)
        for action in RATE_LIMIT_RULES:
            self.addCleanup(self.redis.delete, *self.keys(subject, action))
        return subject

    def keys(self, subject, action):
        return [
            cache.make_key(CommentGuard._rate_limit_key(subject, action, rule))
            for rule in RATE_LIMIT_RULES[action]
        ]

    async def test_concurrent_submits_and_independent_challenges(self):
        results = await asyncio.gather(
            *(CommentGuard.check_rate_limit(self.subject, "submit") for _ in range(20)),
            return_exceptions=True,
        )
        self.assertEqual(results.count(None), 2)
        self.assertEqual(
            sum(isinstance(r, CommentGuardRateLimited) for r in results), 18
        )
        self.assertEqual(
            list(map(int, self.redis.mget(self.keys(self.subject, "submit")))), [2] * 5
        )
        for _ in range(8):
            await CommentGuard.check_rate_limit(self.subject, "challenge")
        with self.assertRaises(CommentGuardRateLimited):
            await CommentGuard.check_rate_limit(self.subject, "challenge")

    async def test_each_window_rejects_atomically_without_extending_ttl(self):
        for action, rules in RATE_LIMIT_RULES.items():
            keys = self.keys(self.subject, action)
            for key, rule in zip(keys, rules, strict=True):
                with self.subTest(action=action, rule=rule):
                    self.redis.delete(*keys)
                    self.redis.set(key, rule.limit - 1, ex=10)
                    await CommentGuard.check_rate_limit(self.subject, action)
                    counts = self.redis.mget(keys)
                    self.assertEqual(int(self.redis.get(key)), rule.limit)
                    self.assertTrue(0 < self.redis.ttl(key) <= 10)
                    for other, window in zip(keys, rules, strict=True):
                        if other != key:
                            self.assertAlmostEqual(
                                self.redis.ttl(other), window.window, delta=2
                            )
                    with self.assertRaises(CommentGuardRateLimited):
                        await CommentGuard.check_rate_limit(self.subject, action)
                    self.assertEqual(self.redis.mget(keys), counts)
                    self.assertTrue(0 < self.redis.ttl(key) <= 10)
                    self.redis.expire(key, 0)
                    await CommentGuard.check_rate_limit(self.subject, action)
                    self.assertEqual(int(self.redis.get(key)), 1)

    async def test_submit_network_rate_limit_across_same_subnet(self):
        for host in range(1, 13):
            subject = self.make_subject(f"198.51.100.{host}")
            await CommentGuard.check_rate_limit(subject, "submit")

        with self.assertRaises(CommentGuardRateLimited):
            await CommentGuard.check_rate_limit(
                self.make_subject("198.51.100.13"), "submit"
            )

        await CommentGuard.check_rate_limit(self.make_subject("198.51.101.1"), "submit")

        for subnet in range(1, 13):
            subject = self.make_subject(f"2001:db8:abcd:{subnet:x}::1")
            await CommentGuard.check_rate_limit(subject, "submit")

        with self.assertRaises(CommentGuardRateLimited):
            await CommentGuard.check_rate_limit(
                self.make_subject("2001:db8:abcd:d::1"), "submit"
            )

        await CommentGuard.check_rate_limit(
            self.make_subject("2001:db8:abce:1::1"), "submit"
        )


@override_settings(CACHES=LOCMEM_CACHE)
class CommentGuardBlockAndCheckTest(TestCase):
    def setUp(self):
        cache.clear()
        self.factory = RequestFactory()

    async def test_is_blocked_caps_and_skips_subsecond_ttl(self):
        fixed_now = datetime(2026, 12, 28, 12, 0, 0, tzinfo=dt_timezone.utc)
        subject = CommentGuard.build_subject("198.51.100.10")
        await CommentBlock.objects.acreate(
            ip_hash=subject.ip_hash,
            expires_at=fixed_now + timedelta(milliseconds=500),
        )
        with patch("api.services.comment.guard.timezone.now", return_value=fixed_now):
            self.assertTrue(await CommentGuard.is_blocked(subject.ip_hash))
        self.assertIsNone(cache.get(CommentBlock.cache_key(subject.ip_hash)))

    async def test_block_cache_and_invalidation(self):
        ip_hash = CommentGuard.build_subject("198.51.100.10").ip_hash
        key = CommentBlock.cache_key(ip_hash)
        self.assertFalse(await CommentGuard.is_blocked(ip_hash))
        self.assertIs(cache.get(key), False)
        block = await CommentBlock.objects.acreate(ip_hash=ip_hash)
        CommentBlock.invalidate_cache([ip_hash])
        self.assertTrue(await CommentGuard.is_blocked(ip_hash))
        self.assertIs(cache.get(key), True)
        await block.adelete()
        CommentBlock.invalidate_cache([ip_hash])
        self.assertFalse(await CommentGuard.is_blocked(ip_hash))

    async def test_temporary_block_caps_ttl_and_expires(self):
        now = datetime(2026, 12, 28, tzinfo=dt_timezone.utc)
        subject = CommentGuard.build_subject("198.51.100.10")
        expires = now + timedelta(minutes=5)
        await CommentBlock.objects.acreate(ip_hash=subject.ip_hash, expires_at=expires)
        for remaining, ttl in [(300, 60), (12, 12), (0, 60)]:
            cache.clear()
            with (
                patch(
                    "api.services.comment.guard.timezone.now",
                    return_value=expires - timedelta(seconds=remaining),
                ),
                patch("api.services.comment.guard.cache.set") as store,
            ):
                self.assertEqual(
                    await CommentGuard.is_blocked(subject.ip_hash), remaining > 0
                )
                self.assertEqual(store.call_args.kwargs["timeout"], ttl)

    async def test_block_dependency_failure(self):
        for method in ("get", "set"):
            with patch(
                f"api.services.comment.guard.cache.{method}",
                side_effect=ConnectionError,
            ):
                with self.assertRaises(CommentGuardUnavailable):
                    await CommentGuard.is_blocked("missing")
        for exc_cls in (DatabaseError, InterfaceError):
            with (
                self.subTest(exc_cls=exc_cls),
                patch("django.db.models.query.QuerySet.afirst", side_effect=exc_cls),
            ):
                with self.assertRaises(CommentGuardUnavailable):
                    await CommentGuard.is_blocked("missing")

    @override_settings(TRUSTED_PROXY_CIDRS=[])
    async def test_check_missing_ip_blocked_and_allowed_without_session(self):
        request = self.factory.post("/", REMOTE_ADDR="198.51.100.10")
        subject = CommentGuard.build_subject("198.51.100.10")
        with patch.object(CommentGuard, "check_rate_limit") as limit:
            with self.assertRaises(CommentGuardForbidden):
                await CommentGuard.check(
                    self.factory.post("/", REMOTE_ADDR=""), "challenge"
                )
            limit.assert_not_awaited()
            self.assertEqual(await CommentGuard.check(request, "challenge"), subject)
            limit.assert_awaited_once_with(subject, "challenge")
            self.assertFalse(hasattr(request, "session"))
            await CommentBlock.objects.acreate(ip_hash=subject.ip_hash)
            CommentBlock.invalidate_cache([subject.ip_hash])
            with self.assertRaises(CommentGuardForbidden):
                await CommentGuard.check(request, "submit")
            limit.assert_awaited_once_with(subject, "challenge")


@override_settings(CACHES=LOCMEM_CACHE)
class ClearCommentIpHashesCommandTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.post = Post.objects.create(
            title="Clear IP hash test",
            content="Body",
            slug="clear-ip-hash-test",
            status="published",
        )

    def setUp(self):
        cache.clear()

    def test_argument_validation(self):
        for bad_args in (
            (),
            ("--dry-run", "--force"),
            ("--force", "--batch-size", "0"),
            ("--dry-run", "--before", "not-a-datetime"),
            ("--dry-run", "--before", "2026-12-29T12:00:00"),
        ):
            with self.subTest(args=bad_args):
                with self.assertRaises(CommandError):
                    call_command("clear_comment_ip_hashes", *bad_args)

    def test_dry_run_and_force_clear_hashes_and_invalidate_cache(self):
        c1 = Comment.objects.create(post=self.post, content="c1", ip_hash="hash-1")
        c2 = Comment.objects.create(post=self.post, content="c2", ip_hash="hash-2")
        c3 = Comment.objects.create(post=self.post, content="c3", ip_hash="")
        CommentBlock.objects.create(ip_hash="hash-1", reason="spam")
        CommentBlock.objects.create(ip_hash="hash-2", reason="abuse")
        cache.set(CommentBlock.cache_key("hash-1"), True, timeout=60)
        cache.set(CommentBlock.cache_key("hash-2"), True, timeout=60)

        dry_out = StringIO()
        call_command("clear_comment_ip_hashes", "--dry-run", stdout=dry_out)
        self.assertIn("2 comment ip_hash(es)", dry_out.getvalue())
        self.assertIn("2 comment block(s)", dry_out.getvalue())
        self.assertEqual(Comment.objects.exclude(ip_hash="").count(), 2)
        self.assertEqual(CommentBlock.objects.count(), 2)

        out = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command(
                "clear_comment_ip_hashes",
                "--force",
                "--batch-size",
                "1",
                stdout=out,
            )

        output = out.getvalue()
        self.assertIn("Cleared 2 comment ip_hash(es)", output)
        self.assertIn("deleted 2 comment block(s)", output)
        for comment in (c1, c2, c3):
            comment.refresh_from_db()
            self.assertEqual(comment.ip_hash, "")
        self.assertEqual(CommentBlock.objects.count(), 0)
        self.assertIsNone(cache.get(CommentBlock.cache_key("hash-1")))
        self.assertIsNone(cache.get(CommentBlock.cache_key("hash-2")))

    def test_before_filter_preserves_newer_records(self):
        cutoff = datetime(2026, 12, 29, 12, 0, 0, tzinfo=dt_timezone.utc)
        old_comment = Comment.objects.create(
            post=self.post, content="old", ip_hash="old-hash"
        )
        new_comment = Comment.objects.create(
            post=self.post, content="new", ip_hash="new-hash"
        )
        Comment.objects.filter(pk=old_comment.pk).update(
            created_at=cutoff - timedelta(minutes=5)
        )
        Comment.objects.filter(pk=new_comment.pk).update(
            created_at=cutoff + timedelta(minutes=5)
        )

        old_block = CommentBlock.objects.create(ip_hash="old-hash")
        new_block = CommentBlock.objects.create(ip_hash="new-hash")
        CommentBlock.objects.filter(pk=old_block.pk).update(
            created_at=cutoff - timedelta(minutes=5)
        )
        CommentBlock.objects.filter(pk=new_block.pk).update(
            created_at=cutoff + timedelta(minutes=5)
        )
        cache.set(CommentBlock.cache_key("old-hash"), True, timeout=60)
        cache.set(CommentBlock.cache_key("new-hash"), True, timeout=60)

        out = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command(
                "clear_comment_ip_hashes",
                "--force",
                "--before",
                cutoff.isoformat(),
                stdout=out,
            )

        old_comment.refresh_from_db()
        new_comment.refresh_from_db()
        self.assertEqual(old_comment.ip_hash, "")
        self.assertEqual(new_comment.ip_hash, "new-hash")
        self.assertFalse(CommentBlock.objects.filter(pk=old_block.pk).exists())
        self.assertTrue(CommentBlock.objects.filter(pk=new_block.pk).exists())
        self.assertIsNone(cache.get(CommentBlock.cache_key("old-hash")))
        self.assertIs(cache.get(CommentBlock.cache_key("new-hash")), True)
