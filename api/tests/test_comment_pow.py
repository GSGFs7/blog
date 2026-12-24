from unittest.mock import patch
from urllib.parse import parse_qs

import httpx2
from django.conf import settings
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
from api.services.comment_pow import CommentPoW
from api.services.oauth_session import OAUTH_IDENTITY_SESSION_KEY

CHALLENGE_URL = "/api/comment/browser/challenge"
SUBMIT_URL = "/api/comment/browser/new"
CAPTCHA_URL = "/api/comment/browser/captcha"


class CommentProofTest(SimpleTestCase):
    def test_pow_v1_vector(self):
        self.assertTrue(CommentPoW.proof_matches("test-token", 1138, 13))
        self.assertFalse(CommentPoW.proof_matches("test-token", 1138, 14))
        self.assertFalse(CommentPoW.proof_matches("test-token", 1137, 13))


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
        self.client, self.headers = self.make_client()
        self.enterContext(patch.object(CommentPoW, "CHALLENGE_DIFFICULTY", 8))
        self.notify = self.enterContext(patch("api.tasks.mail_admins_task.delay"))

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
        self.assertEqual(self.post_json(SUBMIT_URL, data).status_code, 409)
        self.assertEqual(Comment.objects.count(), 1)
        self.notify.assert_not_called()

    def test_get_current_captcha_mode_requires_oauth_and_disables_caching(self):
        anonymous, _ = self.make_client(authenticated=False)
        self.assertEqual(anonymous.get(CAPTCHA_URL).status_code, 401)

        response = self.client.get(CAPTCHA_URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"mode": "pow"})
        self.assertIn("no-store", response["Cache-Control"])

        Captcha.objects.create(mode=Captcha.Mode.NONE)
        self.assertEqual(self.client.get(CAPTCHA_URL).json(), {"mode": "none"})

    def test_both_endpoints_require_oauth_session_and_csrf(self):
        _, data = self.issue_proof()
        anonymous, headers = self.make_client(authenticated=False)
        for url, body in (
            (CHALLENGE_URL, {"post_id": self.post.pk}),
            (SUBMIT_URL, data),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.post_json(url, body, headers={}).status_code, 403)
                response = self.post_json(url, body, client=anonymous, headers=headers)
                self.assertEqual(response.status_code, 401)
        self.assertFalse(Comment.objects.exists())

    def test_invalid_proofs_do_not_consume_challenge(self):
        challenge, data = self.issue_proof()
        other_session, headers = self.make_client()
        self.assertEqual(
            self.post_json(
                SUBMIT_URL, data, client=other_session, headers=headers
            ).status_code,
            400,
        )
        invalid_nonce = next(
            nonce
            for nonce in range(10_000)
            if not CommentPoW.proof_matches(
                challenge["token"], nonce, challenge["difficulty"]
            )
        )
        for change in (
            {"post_id": self.post.pk + 1},
            {"token": f"{challenge['token']}a"},
            {"nonce": invalid_nonce},
            {"content": "  "},
        ):
            with self.subTest(change=change):
                self.assertEqual(
                    self.post_json(SUBMIT_URL, data | change).status_code, 400
                )
        self.assertEqual(
            self.post_json(SUBMIT_URL, data | {"nonce": 2**32}).status_code, 422
        )
        self.assertFalse(Comment.objects.exists())
        self.assertEqual(self.post_json(SUBMIT_URL, data).status_code, 201)

    def test_expired_challenge_is_rejected(self):
        challenge, data = self.issue_proof()
        with patch("api.services.comment_pow.time") as clock:
            clock.time.return_value = challenge["expires_at"]
            self.assertEqual(self.post_json(SUBMIT_URL, data).status_code, 400)
        self.assertFalse(Comment.objects.exists())

    def test_comments_require_published_post_at_issue_and_submit(self):
        _, data = self.issue_proof()
        Post.objects.filter(pk=self.post.pk).update(status="draft")
        self.assertEqual(
            self.post_json(CHALLENGE_URL, {"post_id": self.post.pk}).status_code, 404
        )
        self.assertEqual(self.post_json(SUBMIT_URL, data).status_code, 404)
        self.assertFalse(Comment.objects.exists())

    def test_admin_setting_can_disable_challenges(self):
        Captcha.objects.create(mode=Captcha.Mode.NONE)
        self.assertEqual(
            self.post_json(CHALLENGE_URL, {"post_id": self.post.pk}).status_code, 404
        )
        data = {"post_id": self.post.pk, "content": "hello"}
        self.assertEqual(self.post_json(SUBMIT_URL, data, headers={}).status_code, 403)
        self.assertEqual(self.post_json(SUBMIT_URL, data).status_code, 201)

    def test_turnstile_mode_verifies_hostname_action_and_replay(self):
        captcha = Captcha.objects.create(
            mode=Captcha.Mode.TURNSTILE,
            turnstile_site_key="test-site-key",
            turnstile_hostnames="blog.example.com",
        )
        pow_data = {
            "post_id": self.post.pk,
            "content": "hello",
            "token": "test-pow",
            "nonce": 1,
        }
        self.assertEqual(self.post_json(SUBMIT_URL, pow_data).status_code, 400)
        self.assertEqual(
            self.post_json(CHALLENGE_URL, {"post_id": self.post.pk}).status_code, 404
        )
        data = {
            "post_id": self.post.pk,
            "content": "hello",
            "token": "test-token",
        }
        self.assertEqual(self.post_json(SUBMIT_URL, data).status_code, 503)
        captcha.turnstile_secret = "test-widget-secret"
        captcha.save(update_fields=["turnstile_secret"])
        with patch("api.services.turnstile.httpx2.AsyncClient") as mock_client:
            self.assertEqual(self.post_json(SUBMIT_URL, pow_data).status_code, 400)
            self.assertEqual(
                self.post_json(SUBMIT_URL, data | {"token": "   "}).status_code,
                400,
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

        for result, expected in (
            (
                httpx2.Response(
                    200, json=siteverify | {"hostname": "other.example.com"}
                ),
                400,
            ),
            (httpx2.Response(200, json=siteverify | {"action": "login"}), 400),
            (httpx2.Response(503), 503),
            (httpx2.Response(200, json=siteverify), 201),
        ):
            with patch(
                "api.services.turnstile.httpx2.AsyncClient",
                return_value=fake_client(result),
            ):
                self.assertEqual(self.post_json(SUBMIT_URL, data).status_code, expected)

        with patch("api.services.turnstile.httpx2.AsyncClient") as mock_client:
            self.assertEqual(self.post_json(SUBMIT_URL, data).status_code, 409)
            mock_client.assert_not_called()
        self.assertEqual(Comment.objects.count(), 1)

    def test_submit_rate_limit_is_shared_by_sessions_for_the_same_guest(self):
        Captcha.objects.create(mode=Captcha.Mode.NONE)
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
        self.assertEqual(response.status_code, 429)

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
        self.assertEqual(response.status_code, 429)

    def test_browser_comment_reply_flattens_and_validates_target(self):
        Captcha.objects.create(mode=Captcha.Mode.NONE)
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
                self.assertEqual(response.status_code, 404)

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
                self.assertEqual(response.status_code, 404)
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
        self.assertEqual(response.status_code, 404)
        self.assertFalse(root.replies.filter(status=Comment.Status.PUBLISHED).exists())

    def test_invalid_reply_target_does_not_consume_pow_challenge(self):
        root = Comment.objects.create(content="root", post=self.post, guest=self.guest)
        _, data = self.issue_proof()

        not_found = self.post_json(SUBMIT_URL, data | {"reply_to_id": 999999})
        self.assertEqual(not_found.status_code, 404)

        created = self.post_json(SUBMIT_URL, data | {"reply_to_id": root.pk})
        self.assertEqual(created.status_code, 201)
        reply = Comment.objects.get(pk=created.json()["id"])
        self.assertEqual(reply.root_id, root.pk)
        self.assertEqual(reply.reply_to_id, root.pk)
