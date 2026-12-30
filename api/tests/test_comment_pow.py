from unittest.mock import patch
from urllib.parse import parse_qs

import httpx2
from asgiref.sync import async_to_sync
from django.conf import settings
from django.core import signing
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.utils.crypto import get_random_string

from api.models import (
    Captcha,
    Comment,
    Guest,
    OAuthIdentity,
    OAuthProvider,
    Post,
)
from api.services.comment.pow import CommentPoW
from api.services.oauth_session import OAUTH_IDENTITY_SESSION_KEY

CHALLENGE_URL = "/api/comment/browser/challenge"
SUBMIT_URL = "/api/comment/browser/new"
CAPTCHA_URL = "/api/comment/browser/captcha"


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "comment-pow-unit-tests",
        }
    }
)
class CommentProofTest(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_pow_v1_vector(self):
        self.assertTrue(CommentPoW.proof_matches("test-token", 1138, 13))
        self.assertFalse(CommentPoW.proof_matches("test-token", 1138, 14))
        self.assertFalse(CommentPoW.proof_matches("test-token", 1137, 13))

    def test_subject_binding_dynamic_difficulty_issued_at_and_replay(self):
        now = 1_700_000_000.456
        session_subject = CommentPoW.session_subject("sess-a")
        anon_subject = CommentPoW.anonymous_subject("198.51.100.10/32")

        for subject, other_subject, difficulty in (
            (session_subject, CommentPoW.session_subject("sess-b"), 6),
            (anon_subject, CommentPoW.anonymous_subject("198.51.100.11/32"), 8),
            (
                CommentPoW.session_subject("shared-id"),
                CommentPoW.anonymous_subject("shared-id"),
                7,
            ),
        ):
            with self.subTest(subject=subject, difficulty=difficulty):
                with patch("api.services.comment.pow.time") as clock:
                    clock.time.return_value = now
                    token, issued_difficulty, expires_at = CommentPoW.issue_challenge(
                        subject, 42, difficulty=difficulty
                    )

                self.assertEqual(issued_difficulty, difficulty)
                self.assertEqual(expires_at, int(now) + CommentPoW.CHALLENGE_TTL)

                nonce = next(
                    candidate
                    for candidate in range(100_000)
                    if CommentPoW.proof_matches(token, candidate, difficulty)
                )

                with patch("api.services.comment.pow.time") as clock:
                    clock.time.return_value = now + 2.5
                    self.assertIsNone(
                        CommentPoW.verify_challenge(token, nonce, other_subject, 42)
                    )
                    self.assertIsNone(
                        CommentPoW.verify_challenge(token, nonce, subject, 43)
                    )
                    self.assertIsNone(CommentPoW.verify_challenge(token, nonce, "", 42))
                    verified = CommentPoW.verify_challenge(token, nonce, subject, 42)

                self.assertIsNotNone(verified)
                challenge_id, verified_expires_at, issued_at = verified
                self.assertEqual(verified_expires_at, expires_at)
                self.assertEqual(issued_at, int(now * 1000))

                with patch("api.services.comment.pow.time") as clock:
                    clock.time.return_value = expires_at
                    self.assertIsNone(
                        CommentPoW.verify_challenge(token, nonce, subject, 42)
                    )

                with patch("api.services.comment.pow.time") as clock:
                    clock.time.return_value = now + 3
                    self.assertTrue(
                        async_to_sync(CommentPoW.consume_challenge)(
                            challenge_id, verified_expires_at
                        )
                    )
                    self.assertFalse(
                        async_to_sync(CommentPoW.consume_challenge)(
                            challenge_id, verified_expires_at
                        )
                    )

    def test_rejects_invalid_inputs_and_legacy_payload(self):
        with self.assertRaises(ValueError):
            CommentPoW.issue_challenge("", 1)
        for bad_difficulty in (-1, 0, 256, 257, True):
            with self.subTest(bad_difficulty=bad_difficulty):
                with self.assertRaises(ValueError):
                    CommentPoW.issue_challenge("anon:1", 1, difficulty=bad_difficulty)

        for boundary_difficulty in (1, 255):
            with self.subTest(boundary_difficulty=boundary_difficulty):
                token, issued_difficulty, _ = CommentPoW.issue_challenge(
                    "anon:1", 1, difficulty=boundary_difficulty
                )
                self.assertEqual(issued_difficulty, boundary_difficulty)
                self.assertTrue(token)

        for bad_payload_difficulty in (0, 256):
            with self.subTest(bad_payload_difficulty=bad_payload_difficulty):
                token = signing.dumps(
                    {
                        "id": "boundary-id",
                        "subject": CommentPoW._subject_binding("anon:1"),
                        "post_id": 1,
                        "difficulty": bad_payload_difficulty,
                        "issued_at": 1_700_000_000_000,
                        "expires_at": 9_999_999_999,
                    },
                    salt=CommentPoW.CHALLENGE_SALT,
                )
                self.assertIsNone(CommentPoW.verify_challenge(token, 0, "anon:1", 1))

        legacy_token = signing.dumps(
            {
                "id": "legacy-id",
                "session": "old-binding",
                "post_id": 1,
                "difficulty": 4,
                "expires_at": 9_999_999_999,
            },
            salt=CommentPoW.CHALLENGE_SALT,
        )
        self.assertIsNone(
            CommentPoW.verify_challenge(legacy_token, 0, "session:old", 1)
        )


@override_settings(
    SECURE_SSL_REDIRECT=False,
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "comment-pow-tests",
        }
    },
)
class BrowserCommentTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.post = Post.objects.create(
            title="PoW test", content="Post", slug="pow-test", status="published"
        )
        cls.guest = Guest.objects.create(name="Guest", email="guest@example.com")
        provider = OAuthProvider.objects.create(
            provider_key="example",
            name="Example",
            client_id="client-id",
            client_secret="client-secret",
            authorization_url="https://oauth.example/authorize",
            token_url="https://oauth.example/token",
            userinfo_url="https://oauth.example/user",
        )
        cls.identity = OAuthIdentity.objects.create(
            guest=cls.guest, provider=provider, user_id="provider-user-id"
        )

    def setUp(self):
        cache.clear()
        Captcha.objects.update_or_create(
            pk=1, defaults={"allow_comments": True, "mode": Captcha.Mode.POW}
        )
        self.client, self.headers = self.make_client()
        self.enterContext(patch.object(CommentPoW, "CHALLENGE_DIFFICULTY", 8))
        self.notify = self.enterContext(patch("api.tasks.mail_admins_task.delay"))

    def configure_captcha(self, **defaults):
        Captcha.objects.update_or_create(
            pk=1,
            defaults={"allow_comments": True} | defaults,
        )
        return Captcha.objects.get(pk=1)

    def assert_browser_error(self, response, status: int, code: str):
        self.assertEqual(response.status_code, status)
        payload = response.json()
        self.assertEqual(payload["code"], code)
        self.assertTrue(payload["message"])

    def make_client(self, authenticated=True):
        client = Client(enforce_csrf_checks=True)
        if authenticated:
            session = client.session
            session[OAUTH_IDENTITY_SESSION_KEY] = self.identity.pk
            session.save()
        csrf_token = get_random_string(32)
        client.cookies[settings.CSRF_COOKIE_NAME] = csrf_token
        return client, {"X-CSRFToken": csrf_token}

    def post_json(self, url, data, *, client=None, headers=None):
        return (client or self.client).post(
            url,
            data,
            content_type="application/json",
            headers=self.headers if headers is None else headers,
        )

    def issue_proof(self):
        response = self.post_json(CHALLENGE_URL, {"post_id": self.post.pk})
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response["Cache-Control"])
        challenge = response.json()
        nonce = next(
            nonce
            for nonce in range(10_000)
            if CommentPoW.proof_matches(
                challenge["token"], nonce, challenge["difficulty"]
            )
        )
        return challenge, {
            "post_id": self.post.pk,
            "content": "<em>hello & goodbye</em>",
            "token": challenge["token"],
            "nonce": nonce,
        }

    def test_browser_comment_is_saved_once_with_raw_markdown_and_sanitized_html(self):
        _, data = self.issue_proof()
        response = self.post_json(SUBMIT_URL, data)
        self.assertEqual(response.status_code, 201)
        comment = Comment.objects.get(pk=response.json()["id"])
        self.assertEqual(comment.guest_id, self.guest.pk)
        self.assertEqual(comment.content, "<em>hello & goodbye</em>")
        self.assertEqual(
            comment.content_html,
            "<p>&lt;em&gt;hello &amp; goodbye&lt;/em&gt;</p>\n",
        )
        self.assertGreaterEqual(comment.render_version, 1)
        self.assert_browser_error(
            self.post_json(SUBMIT_URL, data), 409, "captcha_consumed"
        )
        self.assertEqual(Comment.objects.count(), 1)
        self.notify.assert_not_called()

    def test_get_captcha_returns_effective_config_and_issues_csrf_without_session(self):
        Captcha.objects.all().delete()
        anonymous = Client(enforce_csrf_checks=True)
        with (
            patch(
                "django.contrib.sessions.backends.cache.SessionStore.save"
            ) as save_session,
            patch(
                "django.contrib.sessions.backends.cache.SessionStore.asave"
            ) as asave_session,
        ):
            anon_response = anonymous.get(CAPTCHA_URL)

        self.assertEqual(anon_response.status_code, 200)
        self.assertEqual(
            anon_response.json(),
            {
                "mode": "pow",
                "authenticated": False,
                "allow_comments": False,
                "allow_anonymous": False,
                "turnstile_site_key": "",
            },
        )
        self.assertIn("no-store", anon_response["Cache-Control"])
        self.assertIn("private", anon_response["Cache-Control"])
        self.assertIn(settings.CSRF_COOKIE_NAME, anon_response.cookies)
        self.assertNotIn(settings.SESSION_COOKIE_NAME, anon_response.cookies)
        save_session.assert_not_called()
        asave_session.assert_not_called()

        response = self.client.get(CAPTCHA_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "mode": "pow",
                "authenticated": True,
                "allow_comments": False,
                "allow_anonymous": False,
                "turnstile_site_key": "",
            },
        )
        self.assertIn("no-store", response["Cache-Control"])

        captcha = Captcha.objects.create(
            allow_comments=True,
            mode=Captcha.Mode.NONE,
            allow_anonymous=False,
            anonymous_mode=Captcha.Mode.TURNSTILE,
            turnstile_site_key="site-key-123",
            turnstile_hostnames="blog.example.com",
        )
        self.assertEqual(
            self.client.get(CAPTCHA_URL).json(),
            {
                "mode": "none",
                "authenticated": True,
                "allow_comments": True,
                "allow_anonymous": False,
                "turnstile_site_key": "",
            },
        )
        self.assertEqual(
            anonymous.get(CAPTCHA_URL).json(),
            {
                "mode": "turnstile",
                "authenticated": False,
                "allow_comments": True,
                "allow_anonymous": False,
                "turnstile_site_key": "site-key-123",
            },
        )

        captcha.mode = Captcha.Mode.TURNSTILE
        captcha.anonymous_mode = Captcha.Mode.POW
        captcha.save(update_fields=["mode", "anonymous_mode"])
        self.assertEqual(
            self.client.get(CAPTCHA_URL).json(),
            {
                "mode": "turnstile",
                "authenticated": True,
                "allow_comments": True,
                "allow_anonymous": False,
                "turnstile_site_key": "site-key-123",
            },
        )
        self.assertEqual(
            anonymous.get(CAPTCHA_URL).json(),
            {
                "mode": "pow",
                "authenticated": False,
                "allow_comments": True,
                "allow_anonymous": False,
                "turnstile_site_key": "",
            },
        )

        non_oauth_session = Client(enforce_csrf_checks=True)
        session = non_oauth_session.session
        session["unrelated"] = "value"
        session.save()
        self.assertEqual(
            non_oauth_session.get(CAPTCHA_URL).json(),
            {
                "mode": "pow",
                "authenticated": False,
                "allow_comments": True,
                "allow_anonymous": False,
                "turnstile_site_key": "",
            },
        )

        stale_oauth_session = Client(enforce_csrf_checks=True)
        stale_session = stale_oauth_session.session
        stale_session["unrelated"] = "keep-me"
        stale_session[OAUTH_IDENTITY_SESSION_KEY] = 999_999
        stale_session.save()
        self.assertEqual(
            stale_oauth_session.get(CAPTCHA_URL).json(),
            {
                "mode": "pow",
                "authenticated": False,
                "allow_comments": True,
                "allow_anonymous": False,
                "turnstile_site_key": "",
            },
        )
        self.assertNotIn(OAUTH_IDENTITY_SESSION_KEY, stale_oauth_session.session)
        self.assertEqual(stale_oauth_session.session["unrelated"], "keep-me")

    def test_comments_disabled_blocks_writes_while_keeping_reads_available(self):
        existing = Comment.objects.create(
            post=self.post, guest=self.guest, content="existing comment"
        )
        _, data = self.issue_proof()
        Captcha.objects.all().delete()

        anonymous = Client(enforce_csrf_checks=True)
        captcha_response = anonymous.get(CAPTCHA_URL)
        self.assertEqual(captcha_response.status_code, 200)
        self.assertFalse(captcha_response.json()["allow_comments"])
        anon_headers = {
            "X-CSRFToken": captcha_response.cookies[settings.CSRF_COOKIE_NAME].value
        }

        read_response = anonymous.get(f"/api/comment/post/{self.post.pk}/all")
        self.assertEqual(read_response.status_code, 200)
        self.assertEqual(
            [item["id"] for item in read_response.json()["comments"]],
            [existing.pk],
        )

        for client, headers in (
            (self.client, self.headers),
            (anonymous, anon_headers),
        ):
            self.assert_browser_error(
                self.post_json(
                    CHALLENGE_URL,
                    {"post_id": self.post.pk},
                    client=client,
                    headers=headers,
                ),
                403,
                "comments_disabled",
            )
            self.assert_browser_error(
                self.post_json(SUBMIT_URL, data, client=client, headers=headers),
                403,
                "comments_disabled",
            )

        csrf_failure = self.post_json(SUBMIT_URL, data, headers={})
        self.assertEqual(csrf_failure.status_code, 403)
        self.assertNotIn("code", csrf_failure.json())
        self.assertEqual(Comment.objects.count(), 1)

    def test_both_endpoints_enforce_csrf_for_both_visitors_without_creating_session(
        self,
    ):
        _, data = self.issue_proof()
        anonymous = Client(enforce_csrf_checks=True)
        captcha_response = anonymous.get(CAPTCHA_URL)
        self.assertEqual(captcha_response.status_code, 200)
        anon_csrf = captcha_response.cookies[settings.CSRF_COOKIE_NAME].value
        anon_headers = {"X-CSRFToken": anon_csrf}

        oauth_without_csrf_cookie, oauth_headers = self.make_client(authenticated=True)
        del oauth_without_csrf_cookie.cookies[settings.CSRF_COOKIE_NAME]
        mismatched_csrf = get_random_string(32)
        while mismatched_csrf in {self.headers["X-CSRFToken"], anon_csrf}:
            mismatched_csrf = get_random_string(32)

        for url, body in (
            (CHALLENGE_URL, {"post_id": self.post.pk}),
            (SUBMIT_URL, data),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.post_json(url, body, headers={}).status_code, 403)
                self.assertEqual(
                    self.post_json(
                        url, body, headers={"X-CSRFToken": "wrong-token"}
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.post_json(
                        url, body, headers={"X-CSRFToken": mismatched_csrf}
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.post_json(
                        url,
                        body,
                        client=oauth_without_csrf_cookie,
                        headers=oauth_headers,
                    ).status_code,
                    403,
                )

                self.assertEqual(
                    self.post_json(
                        url,
                        body,
                        client=anonymous,
                        headers={**anon_headers, "Origin": "https://untrusted.invalid"},
                    ).status_code,
                    403,
                )
                fresh_anon = Client(enforce_csrf_checks=True)
                self.assertEqual(
                    self.post_json(
                        url, body, client=fresh_anon, headers={}
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.post_json(
                        url,
                        body,
                        client=fresh_anon,
                        headers={"X-CSRFToken": mismatched_csrf},
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.post_json(url, body, client=anonymous, headers={}).status_code,
                    403,
                )
                self.assertEqual(
                    self.post_json(
                        url,
                        body,
                        client=anonymous,
                        headers={"X-CSRFToken": "wrong-token"},
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.post_json(
                        url,
                        body,
                        client=anonymous,
                        headers={"X-CSRFToken": mismatched_csrf},
                    ).status_code,
                    403,
                )

                with (
                    patch(
                        "django.contrib.sessions.backends.cache.SessionStore.save"
                    ) as save_session,
                    patch(
                        "django.contrib.sessions.backends.cache.SessionStore.asave"
                    ) as asave_session,
                ):
                    response = self.post_json(
                        url, body, client=anonymous, headers=anon_headers
                    )
                self.assert_browser_error(response, 401, "not_authenticated")
                self.assertNotIn(settings.SESSION_COOKIE_NAME, response.cookies)
                save_session.assert_not_called()
                asave_session.assert_not_called()
        self.assertFalse(Comment.objects.exists())

    def test_anonymous_ip_rate_limit_does_not_exhaust_oauth_quota(self):
        anonymous = Client(enforce_csrf_checks=True)
        captcha_response = anonymous.get(CAPTCHA_URL)
        anon_headers = {
            "X-CSRFToken": captcha_response.cookies[settings.CSRF_COOKIE_NAME].value
        }

        for _ in range(59):
            self.assertEqual(anonymous.get(CAPTCHA_URL).status_code, 200)
        self.assert_browser_error(anonymous.get(CAPTCHA_URL), 429, "rate_limited")
        self.assertEqual(self.client.get(CAPTCHA_URL).status_code, 200)

        for _ in range(60):
            self.assert_browser_error(
                self.post_json(
                    CHALLENGE_URL,
                    {"post_id": self.post.pk},
                    client=anonymous,
                    headers=anon_headers,
                ),
                401,
                "not_authenticated",
            )
        self.assert_browser_error(
            self.post_json(
                CHALLENGE_URL,
                {"post_id": self.post.pk},
                client=anonymous,
                headers=anon_headers,
            ),
            429,
            "rate_limited",
        )
        self.assertEqual(
            self.post_json(CHALLENGE_URL, {"post_id": self.post.pk}).status_code,
            200,
        )

        self.configure_captcha(mode=Captcha.Mode.NONE)
        body = {"post_id": self.post.pk, "content": "hello"}
        for _ in range(60):
            self.assert_browser_error(
                self.post_json(
                    SUBMIT_URL, body, client=anonymous, headers=anon_headers
                ),
                401,
                "not_authenticated",
            )
        self.assert_browser_error(
            self.post_json(SUBMIT_URL, body, client=anonymous, headers=anon_headers),
            429,
            "rate_limited",
        )
        self.assertEqual(self.post_json(SUBMIT_URL, body).status_code, 201)

    def test_invalid_proofs_do_not_consume_challenge(self):
        challenge, data = self.issue_proof()
        other_session, headers = self.make_client()
        self.assert_browser_error(
            self.post_json(SUBMIT_URL, data, client=other_session, headers=headers),
            400,
            "captcha_invalid",
        )
        self.assert_browser_error(
            self.post_json(SUBMIT_URL, {"post_id": self.post.pk, "content": "hello"}),
            400,
            "captcha_required",
        )
        invalid_nonce = next(
            nonce
            for nonce in range(10_000)
            if not CommentPoW.proof_matches(
                challenge["token"], nonce, challenge["difficulty"]
            )
        )
        for change, expected_code in (
            ({"post_id": self.post.pk + 1}, "captcha_invalid"),
            ({"token": f"{challenge['token']}a"}, "captcha_invalid"),
            ({"nonce": invalid_nonce}, "captcha_invalid"),
            ({"content": "  "}, "invalid_content"),
        ):
            with self.subTest(change=change):
                self.assert_browser_error(
                    self.post_json(SUBMIT_URL, data | change),
                    400,
                    expected_code,
                )
        self.assertEqual(
            self.post_json(SUBMIT_URL, data | {"nonce": 2**32}).status_code, 422
        )
        self.assertFalse(Comment.objects.exists())
        self.assertEqual(self.post_json(SUBMIT_URL, data).status_code, 201)

    def test_expired_challenge_is_rejected(self):
        challenge, data = self.issue_proof()
        with patch("api.services.comment.pow.time") as clock:
            clock.time.return_value = challenge["expires_at"]
            self.assert_browser_error(
                self.post_json(SUBMIT_URL, data), 400, "captcha_invalid"
            )
        self.assertFalse(Comment.objects.exists())

    def test_comments_require_published_post_at_issue_and_submit(self):
        _, data = self.issue_proof()
        Post.objects.filter(pk=self.post.pk).update(status="draft")
        self.assert_browser_error(
            self.post_json(CHALLENGE_URL, {"post_id": self.post.pk}),
            404,
            "post_not_found",
        )
        self.assert_browser_error(
            self.post_json(SUBMIT_URL, data), 404, "post_not_found"
        )
        self.assertFalse(Comment.objects.exists())

    def test_admin_setting_can_disable_challenges(self):
        self.configure_captcha(mode=Captcha.Mode.NONE)
        self.assert_browser_error(
            self.post_json(CHALLENGE_URL, {"post_id": self.post.pk}),
            404,
            "pow_disabled",
        )
        data = {"post_id": self.post.pk, "content": "hello"}
        self.assertEqual(self.post_json(SUBMIT_URL, data, headers={}).status_code, 403)
        self.assertEqual(self.post_json(SUBMIT_URL, data).status_code, 201)

    def test_turnstile_mode_verifies_hostname_action_and_replay(self):
        captcha = self.configure_captcha(
            mode=Captcha.Mode.TURNSTILE,
            turnstile_site_key="test-site-key",
            turnstile_hostnames="blog.example.com",
            turnstile_secret="",
        )
        pow_data = {
            "post_id": self.post.pk,
            "content": "hello",
            "token": "test-pow",
            "nonce": 1,
        }
        self.assert_browser_error(
            self.post_json(SUBMIT_URL, pow_data), 400, "captcha_invalid"
        )
        self.assert_browser_error(
            self.post_json(CHALLENGE_URL, {"post_id": self.post.pk}),
            404,
            "pow_disabled",
        )
        data = {
            "post_id": self.post.pk,
            "content": "hello",
            "token": "test-token",
        }
        self.assert_browser_error(
            self.post_json(SUBMIT_URL, data), 503, "captcha_unavailable"
        )
        captcha.turnstile_secret = "test-widget-secret"
        captcha.save(update_fields=["turnstile_secret"])
        with patch("api.services.turnstile.httpx2.AsyncClient") as mock_client:
            self.assert_browser_error(
                self.post_json(SUBMIT_URL, pow_data), 400, "captcha_invalid"
            )
            self.assert_browser_error(
                self.post_json(SUBMIT_URL, data | {"token": "   "}),
                400,
                "captcha_required",
            )
            mock_client.assert_not_called()
        siteverify = {
            "success": True,
            "action": "comment_submit",
            "hostname": "BLOG.example.com",
        }

        def fake_client(result):
            def siteverify_response(request):
                self.assertEqual(
                    parse_qs(request.content.decode()),
                    {
                        "secret": ["test-widget-secret"],
                        "response": ["test-token"],
                        "remoteip": ["127.0.0.1"],
                    },
                )
                return result

            return httpx2.AsyncClient(
                transport=httpx2.MockTransport(siteverify_response)
            )

        for result, expected_status, expected_code in (
            (
                httpx2.Response(
                    200, json=siteverify | {"hostname": "other.example.com"}
                ),
                400,
                "captcha_invalid",
            ),
            (
                httpx2.Response(200, json=siteverify | {"action": "login"}),
                400,
                "captcha_invalid",
            ),
            (httpx2.Response(503), 503, "captcha_unavailable"),
            (httpx2.Response(200, json=siteverify), 201, None),
        ):
            with (
                patch(
                    "api.services.turnstile.httpx2.AsyncClient",
                    return_value=fake_client(result),
                ),
                self.assertLogs("api.services.turnstile", level="WARNING")
                if expected_status == 503
                else self.assertNoLogs("api.services.turnstile", level="WARNING"),
            ):
                response = self.post_json(SUBMIT_URL, data)
                if expected_code is None:
                    self.assertEqual(response.status_code, expected_status)
                else:
                    self.assert_browser_error(response, expected_status, expected_code)

        with patch("api.services.turnstile.httpx2.AsyncClient") as mock_client:
            self.assert_browser_error(
                self.post_json(SUBMIT_URL, data), 409, "captcha_consumed"
            )
            mock_client.assert_not_called()
        self.assertEqual(Comment.objects.count(), 1)

    def test_submit_rate_limit_is_shared_by_sessions_for_the_same_guest(self):
        self.configure_captcha(mode=Captcha.Mode.NONE)
        data = {"post_id": self.post.pk, "content": "hello"}
        for _ in range(10):
            self.assertEqual(self.post_json(SUBMIT_URL, data).status_code, 201)
        other_session, headers = self.make_client()
        response = self.post_json(
            SUBMIT_URL,
            data,
            client=other_session,
            headers=headers,
        )
        self.assert_browser_error(response, 429, "rate_limited")

    def test_challenge_rate_limit_is_shared_by_sessions_for_the_same_guest(self):
        for _ in range(10):
            self.assertEqual(
                self.post_json(CHALLENGE_URL, {"post_id": self.post.pk}).status_code,
                200,
            )
        other_session, headers = self.make_client()
        response = self.post_json(
            CHALLENGE_URL,
            {"post_id": self.post.pk},
            client=other_session,
            headers=headers,
        )
        self.assert_browser_error(response, 429, "rate_limited")

    def test_browser_comment_reply_flattens_and_validates_target(self):
        self.configure_captcha(mode=Captcha.Mode.NONE)
        other_post = Post.objects.create(
            title="Other", content="Other", slug="other-pow-post", status="published"
        )
        other_post_comment = Comment.objects.create(
            content="other post comment", post=other_post, guest=self.guest
        )
        hidden_comment = Comment.objects.create(
            content="hidden",
            post=self.post,
            guest=self.guest,
            status=Comment.Status.PENDING,
        )
        reply_under_hidden = Comment.objects.create(
            content="reply under hidden root",
            post=self.post,
            guest=self.guest,
            root=hidden_comment,
            reply_to=hidden_comment,
        )
        root = Comment.objects.create(content="root", post=self.post, guest=self.guest)

        for bad_target in (
            other_post_comment.pk,
            hidden_comment.pk,
            reply_under_hidden.pk,
            999999,
        ):
            with self.subTest(bad_target=bad_target):
                response = self.post_json(
                    SUBMIT_URL,
                    {
                        "post_id": self.post.pk,
                        "content": "reply",
                        "reply_to_id": bad_target,
                    },
                )
                self.assert_browser_error(response, 404, "reply_target_not_found")

        first = self.post_json(
            SUBMIT_URL,
            {
                "post_id": self.post.pk,
                "content": "reply to root",
                "reply_to_id": root.pk,
            },
        )
        self.assertEqual(first.status_code, 201)
        first_comment = Comment.objects.get(pk=first.json()["id"])
        self.assertEqual(first_comment.root_id, root.pk)
        self.assertEqual(first_comment.reply_to_id, root.pk)

        second = self.post_json(
            SUBMIT_URL,
            {
                "post_id": self.post.pk,
                "content": "reply to reply",
                "reply_to_id": first_comment.pk,
            },
        )
        self.assertEqual(second.status_code, 201)
        second_comment = Comment.objects.get(pk=second.json()["id"])
        self.assertEqual(second_comment.root_id, root.pk)
        self.assertEqual(second_comment.reply_to_id, first_comment.pk)

    def test_rechecks_reply_visibility_after_captcha(self):
        root = Comment.objects.create(post=self.post, content="root")
        reply = Comment.objects.create(
            post=self.post, root=root, reply_to=root, content="reply"
        )

        async def hide_root(*args):
            await Comment.objects.filter(pk=root.pk).aupdate(status=Comment.Status.SPAM)
            return True

        async def remove_reply(*args):
            await Comment.objects.filter(pk=reply.pk).adelete()
            return True

        for change in (hide_root, remove_reply):
            with self.subTest(change=change.__name__):
                Comment.objects.filter(pk=root.pk).update(
                    status=Comment.Status.PUBLISHED
                )
                _, data = self.issue_proof()
                with patch.object(CommentPoW, "consume_challenge", side_effect=change):
                    response = self.post_json(
                        SUBMIT_URL, data | {"reply_to_id": reply.pk}
                    )
                self.assert_browser_error(response, 404, "reply_target_not_found")
                self.assertFalse(Comment.objects.filter(reply_to_id=reply.pk).exists())

    def test_deleted_root_losing_last_visible_reply_during_captcha(self):
        root = Comment.objects.create(
            post=self.post, content="root", status=Comment.Status.DELETED
        )
        reply = Comment.objects.create(
            post=self.post, root=root, reply_to=root, content="reply"
        )

        async def hide_reply(*args):
            await Comment.objects.filter(pk=reply.pk).aupdate(
                status=Comment.Status.SPAM
            )
            return True

        _, data = self.issue_proof()
        with patch.object(CommentPoW, "consume_challenge", side_effect=hide_reply):
            response = self.post_json(SUBMIT_URL, data | {"reply_to_id": root.pk})
        self.assert_browser_error(response, 404, "reply_target_not_found")
        self.assertFalse(root.replies.filter(status=Comment.Status.PUBLISHED).exists())

    def test_invalid_reply_target_does_not_consume_pow_challenge(self):
        root = Comment.objects.create(content="root", post=self.post, guest=self.guest)
        _, data = self.issue_proof()

        not_found = self.post_json(SUBMIT_URL, data | {"reply_to_id": 999999})
        self.assert_browser_error(not_found, 404, "reply_target_not_found")

        created = self.post_json(SUBMIT_URL, data | {"reply_to_id": root.pk})
        self.assertEqual(created.status_code, 201)
        reply = Comment.objects.get(pk=created.json()["id"])
        self.assertEqual(reply.root_id, root.pk)
        self.assertEqual(reply.reply_to_id, root.pk)

    def test_rechecks_allow_comments_inside_submit_transaction(self):
        _, data = self.issue_proof()

        async def disable_comments(*args):
            await Captcha.objects.filter(pk=1).aupdate(allow_comments=False)
            return True

        with patch.object(
            CommentPoW, "consume_challenge", side_effect=disable_comments
        ):
            response = self.post_json(SUBMIT_URL, data)
        self.assert_browser_error(response, 403, "comments_disabled")
        self.assertFalse(Comment.objects.exists())
