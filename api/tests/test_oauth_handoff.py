import asyncio
import secrets
import time
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

from asgiref.sync import async_to_sync
from django.conf import settings
from django.contrib.auth import SESSION_KEY, get_user_model
from django.core.cache import cache
from django.test import Client, SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse

from accounts.services.login_flow import PREAUTH_SESSION_KEY
from api.checks import (
    check_oauth_handoff_deploy_settings,
    check_oauth_handoff_settings,
)
from api.models import Guest, OAuthIdentity, OAuthProvider
from api.services import OAuthHandoff, OAuthProviderResponseError
from api.services.oauth_session import OAUTH_IDENTITY_SESSION_KEY

BLOG_HOST = "blog.example.com"
MOMENTS_HOST = "moments.other.tld"
OTHER_ALLOWED_HOST = "other.allowed.tld"

TEST_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "oauth-handoff-tests",
    },
    "image_metadata": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "oauth-handoff-image-tests",
    },
}


@override_settings(
    CACHES=TEST_CACHES,
    SECURE_SSL_REDIRECT=False,
    ALLOWED_HOSTS=[BLOG_HOST, MOMENTS_HOST, OTHER_ALLOWED_HOST, "evil.example.com"],
    OAUTH_HANDOFF_AUTH_ORIGIN=f"http://{BLOG_HOST}",
    OAUTH_HANDOFF_ALLOWED_ORIGINS=[
        f"http://{MOMENTS_HOST}",
        f"http://{OTHER_ALLOWED_HOST}",
    ],
)
class OAuthHandoffTest(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.provider = OAuthProvider.objects.create(
            provider_key="github",
            name="GitHub",
            client_id="client-id",
            client_secret="client-secret",
            authorization_url="https://oauth.example/authorize",
            token_url="https://oauth.example/token",
            userinfo_url="https://oauth.example/user",
            scope="read:user",
        )
        self.guest = Guest.objects.create(
            name="Author",
            email="author@example.com",
            is_admin=True,
        )
        self.identity = OAuthIdentity.objects.create(
            guest=self.guest,
            provider=self.provider,
            user_id="github-1",
        )
        self.blog_client = Client(enforce_csrf_checks=True)
        self.moments_client = Client(enforce_csrf_checks=True)

    def tearDown(self):
        cache.clear()

    def _start_handoff(
        self,
        *,
        provider_key: str = "github",
        return_to: str = "/",
        host: str = MOMENTS_HOST,
        client: Client | None = None,
        extra: dict | None = None,
    ):
        active_client = client or self.moments_client
        return active_client.get(
            "/api/auth/oauth/handoff/start",
            {"provider_key": provider_key, "return_to": return_to},
            HTTP_HOST=host,
            **(extra or {}),
        )

    def _relay_login(
        self,
        handoff_id: str,
        *,
        provider_key: str = "github",
        host: str = BLOG_HOST,
        client: Client | None = None,
        extra: dict | None = None,
    ):
        active_client = client or self.blog_client
        return active_client.get(
            f"/api/auth/oauth/{provider_key}/login",
            {"handoff_id": handoff_id},
            HTTP_HOST=host,
            **(extra or {}),
        )

    def _relay_callback(
        self,
        state: str,
        *,
        provider_key: str = "github",
        code: str = "auth-code",
        error: str = "",
        identity: OAuthIdentity | None = None,
        host: str = BLOG_HOST,
        client: Client | None = None,
        extra: dict | None = None,
    ):
        active_client = client or self.blog_client
        params = {"state": state}
        if error:
            params["error"] = error
        elif code:
            params["code"] = code
        target_identity = identity or self.identity
        with patch(
            "api.services.oauth.OAuthService.login",
            new=AsyncMock(return_value=target_identity),
        ):
            return active_client.get(
                f"/api/auth/oauth/{provider_key}/callback",
                params,
                HTTP_HOST=host,
                **(extra or {}),
            )

    @staticmethod
    def _binding_cookie_entry(response):
        prefix = f"{settings.OAUTH_HANDOFF_COOKIE_NAME}_"
        matches = [
            (name, morsel)
            for name, morsel in response.cookies.items()
            if name.startswith(prefix)
        ]
        assert len(matches) == 1, f"Expected 1 binding cookie, got {matches}"
        return matches[0]

    def test_full_cross_domain_handoff_preserves_blog_session_and_rotates_csrf(self):
        staff = get_user_model().objects.create_user(
            username="admin",
            password="password",
            is_staff=True,
        )
        self.blog_client.force_login(staff)
        blog_session_key_before = self.blog_client.session.session_key

        other_guest = Guest.objects.create(
            name="Previous Guest",
            email="prev@example.com",
        )
        other_identity = OAuthIdentity.objects.create(
            guest=other_guest,
            provider=self.provider,
            user_id="github-prev",
        )
        moments_session = self.moments_client.session
        moments_session[OAUTH_IDENTITY_SESSION_KEY] = other_identity.pk
        moments_session.save()
        moments_session_key_before = self.moments_client.session.session_key

        me_before = self.moments_client.get(
            "/api/auth/oauth/me", HTTP_HOST=MOMENTS_HOST
        )
        self.assertEqual(me_before.status_code, 200)
        pre_login_csrf = self.moments_client.cookies["csrftoken"].value

        start_response = self._start_handoff(return_to="/timeline?tag=dev")
        self.assertEqual(start_response.status_code, 302)
        self.assertEqual(start_response["Referrer-Policy"], "no-referrer")
        self.assertIn("no-store", start_response["Cache-Control"])

        cookie_name, bind_cookie = self._binding_cookie_entry(start_response)
        self.assertTrue(bind_cookie.value)
        self.assertTrue(bind_cookie["httponly"])
        self.assertEqual(bind_cookie["samesite"], "Lax")
        self.assertEqual(bind_cookie["path"], OAuthHandoff.COOKIE_PATH)
        self.assertNotIn(bind_cookie.value, start_response["Location"])
        self.assertEqual(
            self.moments_client.session.session_key, moments_session_key_before
        )

        login_parts = urlsplit(start_response["Location"])
        self.assertEqual(
            f"{login_parts.scheme}://{login_parts.netloc}", f"http://{BLOG_HOST}"
        )
        self.assertEqual(login_parts.path, "/api/auth/oauth/github/login")
        handoff_id = parse_qs(login_parts.query)["handoff_id"][0]

        cached_init = cache.get(f"oauth_handoff:init:{handoff_id}")
        self.assertIsNotNone(cached_init)
        self.assertNotIn(bind_cookie.value, str(cached_init))

        login_response = self._relay_login(handoff_id)
        self.assertEqual(login_response.status_code, 302)
        self.assertEqual(login_response["Referrer-Policy"], "no-referrer")
        self.assertNotIn(settings.SESSION_COOKIE_NAME, login_response.cookies)

        auth_query = parse_qs(urlsplit(login_response["Location"]).query)
        state = auth_query["state"][0]
        self.assertTrue(state.startswith(OAuthHandoff.STATE_PREFIX))
        self.assertEqual(auth_query["code_challenge_method"], ["S256"])

        cached_state = cache.get(f"oauth_handoff:state:{state}")
        self.assertIsNotNone(cached_state)
        self.assertNotIn(bind_cookie.value, str(cached_state))

        replay_login = self._relay_login(handoff_id)
        self.assertEqual(replay_login.status_code, 302)
        self.assertEqual(replay_login["Referrer-Policy"], "no-referrer")
        self.assertEqual(
            replay_login["Location"],
            f"http://{BLOG_HOST}{reverse('login')}?oauth_error=session_expired",
        )

        with patch(
            "api.services.oauth.OAuthService.login",
            new=AsyncMock(return_value=self.identity),
        ) as oauth_login:
            callback_response = self.blog_client.get(
                "/api/auth/oauth/github/callback",
                {"state": state, "code": "auth-code"},
                HTTP_HOST=BLOG_HOST,
            )

        self.assertEqual(callback_response.status_code, 302)
        self.assertEqual(callback_response["Referrer-Policy"], "no-referrer")
        self.assertNotIn(settings.SESSION_COOKIE_NAME, callback_response.cookies)
        oauth_login.assert_awaited_once()
        self.assertEqual(
            oauth_login.await_args.kwargs["redirect_uri"],
            f"http://{BLOG_HOST}/api/auth/oauth/github/callback",
        )

        self.assertEqual(self.blog_client.session.session_key, blog_session_key_before)
        self.assertEqual(str(self.blog_client.session[SESSION_KEY]), str(staff.pk))
        self.assertNotIn(OAUTH_IDENTITY_SESSION_KEY, self.blog_client.session)

        replay_callback = self._relay_callback(state)
        self.assertEqual(replay_callback.status_code, 302)
        self.assertEqual(replay_callback["Referrer-Policy"], "no-referrer")
        self.assertEqual(
            replay_callback["Location"],
            f"http://{BLOG_HOST}{reverse('login')}?oauth_error=session_expired",
        )

        complete_parts = urlsplit(callback_response["Location"])
        self.assertEqual(
            f"{complete_parts.scheme}://{complete_parts.netloc}",
            f"http://{MOMENTS_HOST}",
        )
        self.assertEqual(complete_parts.path, "/api/auth/oauth/handoff/complete")
        ticket = parse_qs(complete_parts.query)["ticket"][0]

        cached_ticket = cache.get(f"oauth_handoff:ticket:{ticket}")
        self.assertIsNotNone(cached_ticket)
        self.assertNotIn(bind_cookie.value, str(cached_ticket))

        complete_response = self.moments_client.get(
            "/api/auth/oauth/handoff/complete",
            {"ticket": ticket},
            HTTP_HOST=MOMENTS_HOST,
        )
        self.assertEqual(complete_response.status_code, 302)
        self.assertEqual(complete_response["Location"], "/timeline?tag=dev")
        self.assertEqual(complete_response["Referrer-Policy"], "no-referrer")
        deleted_cookie = complete_response.cookies[cookie_name]
        self.assertEqual(deleted_cookie.value, "")
        self.assertEqual(deleted_cookie["max-age"], 0)
        self.assertIn("csrftoken", complete_response.cookies)

        self.assertNotEqual(
            self.moments_client.session.session_key, moments_session_key_before
        )
        self.assertEqual(
            self.moments_client.session[OAUTH_IDENTITY_SESSION_KEY], self.identity.pk
        )

        stale_client = Client(enforce_csrf_checks=True)
        stale_client.cookies[settings.SESSION_COOKIE_NAME] = moments_session_key_before
        self.assertEqual(
            stale_client.get("/api/auth/oauth/me", HTTP_HOST=MOMENTS_HOST).status_code,
            401,
        )

        self.assertEqual(
            self.moments_client.post(
                "/api/auth/oauth/logout",
                HTTP_HOST=MOMENTS_HOST,
                HTTP_X_CSRFTOKEN=pre_login_csrf,
            ).status_code,
            403,
        )

        me_response = self.moments_client.get(
            "/api/auth/oauth/me",
            HTTP_HOST=MOMENTS_HOST,
        )
        self.assertEqual(me_response.status_code, 200)
        self.assertEqual(me_response.json()["identity_id"], self.identity.pk)
        self.assertTrue(me_response.json()["is_admin"])

        rotated_csrf = self.moments_client.cookies["csrftoken"].value
        self.assertEqual(
            self.moments_client.post(
                "/api/auth/oauth/logout",
                HTTP_HOST=MOMENTS_HOST,
                HTTP_X_CSRFTOKEN=rotated_csrf,
            ).status_code,
            204,
        )

        replay_complete = self.moments_client.get(
            "/api/auth/oauth/handoff/complete",
            {"ticket": ticket},
            HTTP_HOST=MOMENTS_HOST,
        )
        self.assertEqual(replay_complete.status_code, 302)
        self.assertEqual(replay_complete["Location"], "/?oauth_error=session_expired")

    def test_empty_handoff_id_preserves_blog_staff_session_and_pending_2fa(self):
        staff = get_user_model().objects.create_user(
            username="admin",
            password="password",
            is_staff=True,
        )
        self.blog_client.force_login(staff)
        staff_session_key = self.blog_client.session.session_key

        response = self._relay_login("")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertEqual(
            response["Location"],
            f"http://{BLOG_HOST}{reverse('login')}?oauth_error=invalid_request",
        )
        self.assertEqual(self.blog_client.session.session_key, staff_session_key)
        self.assertEqual(str(self.blog_client.session[SESSION_KEY]), str(staff.pk))

        preauth_client = Client(enforce_csrf_checks=True)
        session = preauth_client.session
        session[PREAUTH_SESSION_KEY] = {"user_id": str(staff.pk)}
        session.save()

        malformed = self._relay_login("", client=preauth_client)
        self.assertEqual(malformed.status_code, 302)
        self.assertEqual(
            preauth_client.session[PREAUTH_SESSION_KEY],
            {"user_id": str(staff.pk)},
        )

        start = self._start_handoff(return_to="/")
        handoff_id = parse_qs(urlsplit(start["Location"]).query)["handoff_id"][0]
        valid_login = self._relay_login(handoff_id, client=preauth_client)
        self.assertEqual(valid_login.status_code, 302)
        state = parse_qs(urlsplit(valid_login["Location"]).query)["state"][0]
        valid_cb = self._relay_callback(state, client=preauth_client)
        self.assertEqual(valid_cb.status_code, 302)
        self.assertEqual(
            preauth_client.session[PREAUTH_SESSION_KEY],
            {"user_id": str(staff.pk)},
        )

    def test_concurrent_two_tab_handoffs_complete_in_either_order(self):
        for complete_b_first in (False, True):
            with self.subTest(complete_b_first=complete_b_first):
                browser = Client(enforce_csrf_checks=True)

                start_a = self._start_handoff(return_to="/tab-a", client=browser)
                start_b = self._start_handoff(return_to="/tab-b", client=browser)

                handoff_a = parse_qs(urlsplit(start_a["Location"]).query)["handoff_id"][
                    0
                ]
                handoff_b = parse_qs(urlsplit(start_b["Location"]).query)["handoff_id"][
                    0
                ]

                empty_complete = browser.get(
                    "/api/auth/oauth/handoff/complete",
                    HTTP_HOST=MOMENTS_HOST,
                )
                self.assertEqual(empty_complete.status_code, 302)
                self.assertEqual(empty_complete.cookies, {})

                login_a = self._relay_login(handoff_a)
                login_b = self._relay_login(handoff_b)
                state_a = parse_qs(urlsplit(login_a["Location"]).query)["state"][0]
                state_b = parse_qs(urlsplit(login_b["Location"]).query)["state"][0]

                cb_a = self._relay_callback(state_a)
                cb_b = self._relay_callback(state_b)
                ticket_a = parse_qs(urlsplit(cb_a["Location"]).query)["ticket"][0]
                ticket_b = parse_qs(urlsplit(cb_b["Location"]).query)["ticket"][0]

                order = (
                    [(ticket_b, "/tab-b"), (ticket_a, "/tab-a")]
                    if complete_b_first
                    else [(ticket_a, "/tab-a"), (ticket_b, "/tab-b")]
                )
                for ticket, expected_location in order:
                    res = browser.get(
                        "/api/auth/oauth/handoff/complete",
                        {"ticket": ticket},
                        HTTP_HOST=MOMENTS_HOST,
                    )
                    self.assertEqual(res.status_code, 302)
                    self.assertEqual(res["Location"], expected_location)
                    self.assertEqual(
                        browser.session[OAUTH_IDENTITY_SESSION_KEY],
                        self.identity.pk,
                    )

    def test_start_and_complete_reject_unlisted_origin(self):
        start_response = self._start_handoff(host="evil.example.com")
        self.assertEqual(start_response.status_code, 403)

        complete_response = self.moments_client.get(
            "/api/auth/oauth/handoff/complete",
            {"ticket": "some-ticket-1234567890"},
            HTTP_HOST="evil.example.com",
        )
        self.assertEqual(complete_response.status_code, 403)

    @override_settings(OAUTH_HANDOFF_AUTH_ORIGIN="")
    def test_start_rejects_when_auth_origin_unconfigured(self):
        response = self._start_handoff()
        self.assertEqual(response.status_code, 403)

    @override_settings(
        OAUTH_HANDOFF_ALLOWED_ORIGINS=[
            f"http://{BLOG_HOST}",
            f"http://{BLOG_HOST}:8080",
            f"http://{MOMENTS_HOST}",
        ]
    )
    def test_allowed_origins_excludes_blog_hostname(self):
        self.assertEqual(
            OAuthHandoff.allowed_origins(),
            frozenset({f"http://{MOMENTS_HOST}"}),
        )
        self.assertEqual(self._start_handoff(host=BLOG_HOST).status_code, 403)

    def test_start_sanitizes_unsafe_and_normalized_blocked_return_to(self):
        for unsafe in (
            "https://evil.example.com/phish",
            "//evil.example.com/phish",
            "/not-admin/",
            "/account/two_factor/verify/",
            "/timeline/../not-admin/",
            "/account/%74wo_factor/",
            "/api/auth/oauth/github/login",
            "/%2fnot-admin/",
        ):
            with self.subTest(unsafe=unsafe):
                start_response = self._start_handoff(return_to=unsafe)
                self.assertEqual(start_response.status_code, 302)
                handoff_id = parse_qs(urlsplit(start_response["Location"]).query)[
                    "handoff_id"
                ][0]
                login_response = self._relay_login(handoff_id)
                state = parse_qs(urlsplit(login_response["Location"]).query)["state"][0]
                callback_response = self._relay_callback(state, error="access_denied")
                self.assertEqual(
                    callback_response["Location"],
                    f"http://{MOMENTS_HOST}/?oauth_error=authorization_rejected",
                )

    def test_handoff_errors_return_to_moments_origin(self):
        start_response = self._start_handoff(return_to="/compose?draft=1")
        handoff_id = parse_qs(urlsplit(start_response["Location"]).query)["handoff_id"][
            0
        ]
        login_response = self._relay_login(handoff_id)
        state = parse_qs(urlsplit(login_response["Location"]).query)["state"][0]

        with patch(
            "api.services.oauth.OAuthService.login",
            new=AsyncMock(side_effect=OAuthProviderResponseError("upstream down")),
        ):
            callback_response = self.blog_client.get(
                "/api/auth/oauth/github/callback",
                {"state": state, "code": "auth-code"},
                HTTP_HOST=BLOG_HOST,
            )

        self.assertEqual(callback_response.status_code, 302)
        self.assertEqual(callback_response["Referrer-Policy"], "no-referrer")
        self.assertEqual(
            callback_response["Location"],
            f"http://{MOMENTS_HOST}/compose?draft=1&oauth_error=provider_error",
        )

    def test_login_provider_mismatch_returns_to_moments(self):
        start = self._start_handoff(return_to="/compose?draft=1")
        handoff_id = parse_qs(urlsplit(start["Location"]).query)["handoff_id"][0]
        mismatch = self._relay_login(handoff_id, provider_key="other")
        self.assertEqual(mismatch.status_code, 302)
        self.assertEqual(
            mismatch["Location"],
            f"http://{MOMENTS_HOST}/compose?draft=1&oauth_error=session_expired",
        )

    def test_provider_mismatch_rechecks_target_allowlist(self):
        start = self._start_handoff(return_to="/compose")
        handoff_id = parse_qs(urlsplit(start["Location"]).query)["handoff_id"][0]
        with self.settings(OAUTH_HANDOFF_ALLOWED_ORIGINS=[]):
            mismatch = self._relay_login(handoff_id, provider_key="other")
        self.assertEqual(
            mismatch["Location"],
            f"http://{BLOG_HOST}{reverse('login')}?oauth_error=session_expired",
        )

    def test_callback_rejects_provider_mismatch(self):
        OAuthProvider.objects.create(
            provider_key="other",
            name="Other",
            client_id="client-id",
            client_secret="client-secret",
            authorization_url="https://other.example/authorize",
            token_url="https://other.example/token",
            userinfo_url="https://other.example/user",
        )
        start = self._start_handoff(return_to="/compose?draft=1")
        handoff_id = parse_qs(urlsplit(start["Location"]).query)["handoff_id"][0]
        login = self._relay_login(handoff_id)
        state = parse_qs(urlsplit(login["Location"]).query)["state"][0]

        mismatch = self._relay_callback(state, provider_key="other")
        self.assertEqual(mismatch.status_code, 302)
        self.assertEqual(mismatch["Referrer-Policy"], "no-referrer")
        self.assertEqual(
            mismatch["Location"],
            f"http://{MOMENTS_HOST}/compose?draft=1&oauth_error=session_expired",
        )

    def test_complete_rejects_missing_and_wrong_binding_cookie_and_burns_ticket(self):
        for send_wrong_cookie in (False, True):
            with self.subTest(send_wrong_cookie=send_wrong_cookie):
                start_response = self._start_handoff(return_to="/feed")
                cookie_name, _ = self._binding_cookie_entry(start_response)
                handoff_id = parse_qs(urlsplit(start_response["Location"]).query)[
                    "handoff_id"
                ][0]
                login_response = self._relay_login(handoff_id)
                state = parse_qs(urlsplit(login_response["Location"]).query)["state"][0]
                callback_response = self._relay_callback(state)
                ticket = parse_qs(urlsplit(callback_response["Location"]).query)[
                    "ticket"
                ][0]

                victim_client = Client(enforce_csrf_checks=True)
                if send_wrong_cookie:
                    victim_client.cookies[cookie_name] = "wrong-secret-value"
                forged_response = victim_client.get(
                    "/api/auth/oauth/handoff/complete",
                    {"ticket": ticket},
                    HTTP_HOST=MOMENTS_HOST,
                )
                self.assertEqual(forged_response.status_code, 302)
                self.assertEqual(
                    forged_response["Location"], "/feed?oauth_error=invalid_request"
                )
                self.assertNotIn(OAUTH_IDENTITY_SESSION_KEY, victim_client.session)

                after_burn = self.moments_client.get(
                    "/api/auth/oauth/handoff/complete",
                    {"ticket": ticket},
                    HTTP_HOST=MOMENTS_HOST,
                )
                self.assertEqual(after_burn.status_code, 302)
                self.assertEqual(
                    after_burn["Location"], "/?oauth_error=session_expired"
                )
                self.assertNotIn(
                    OAUTH_IDENTITY_SESSION_KEY, self.moments_client.session
                )

    def test_complete_rejects_disabled_provider_and_deleted_identity(self):
        start1 = self._start_handoff(return_to="/feed")
        handoff1 = parse_qs(urlsplit(start1["Location"]).query)["handoff_id"][0]
        state1 = parse_qs(urlsplit(self._relay_login(handoff1)["Location"]).query)[
            "state"
        ][0]
        ticket1 = parse_qs(urlsplit(self._relay_callback(state1)["Location"]).query)[
            "ticket"
        ][0]

        self.provider.is_active = False
        self.provider.save(update_fields=["is_active"])
        disabled_response = self.moments_client.get(
            "/api/auth/oauth/handoff/complete",
            {"ticket": ticket1},
            HTTP_HOST=MOMENTS_HOST,
        )
        self.assertEqual(disabled_response.status_code, 302)
        self.assertEqual(
            disabled_response["Location"], "/feed?oauth_error=session_expired"
        )
        self.assertNotIn(OAUTH_IDENTITY_SESSION_KEY, self.moments_client.session)

        self.provider.is_active = True
        self.provider.save(update_fields=["is_active"])
        start2 = self._start_handoff(return_to="/feed")
        handoff2 = parse_qs(urlsplit(start2["Location"]).query)["handoff_id"][0]
        state2 = parse_qs(urlsplit(self._relay_login(handoff2)["Location"]).query)[
            "state"
        ][0]
        ticket2 = parse_qs(urlsplit(self._relay_callback(state2)["Location"]).query)[
            "ticket"
        ][0]

        self.identity.delete()
        deleted_response = self.moments_client.get(
            "/api/auth/oauth/handoff/complete",
            {"ticket": ticket2},
            HTTP_HOST=MOMENTS_HOST,
        )
        self.assertEqual(deleted_response.status_code, 302)
        self.assertEqual(
            deleted_response["Location"], "/feed?oauth_error=session_expired"
        )
        self.assertNotIn(OAUTH_IDENTITY_SESSION_KEY, self.moments_client.session)

    def test_complete_rejects_wrong_target_origin_and_ttl_boundaries(self):
        start_response = self._start_handoff(return_to="/")
        handoff_id = parse_qs(urlsplit(start_response["Location"]).query)["handoff_id"][
            0
        ]
        state = parse_qs(urlsplit(self._relay_login(handoff_id)["Location"]).query)[
            "state"
        ][0]
        ticket = parse_qs(urlsplit(self._relay_callback(state)["Location"]).query)[
            "ticket"
        ][0]

        wrong_origin_response = self.moments_client.get(
            "/api/auth/oauth/handoff/complete",
            {"ticket": ticket},
            HTTP_HOST=OTHER_ALLOWED_HOST,
        )
        self.assertEqual(wrong_origin_response.status_code, 302)
        self.assertEqual(
            wrong_origin_response["Location"], "/?oauth_error=session_expired"
        )

        for delta in (settings.OAUTH_HANDOFF_TICKET_TTL, -60):
            with self.subTest(delta=delta):
                start = self._start_handoff(return_to="/")
                hid = parse_qs(urlsplit(start["Location"]).query)["handoff_id"][0]
                st = parse_qs(urlsplit(self._relay_login(hid)["Location"]).query)[
                    "state"
                ][0]
                tk = parse_qs(urlsplit(self._relay_callback(st)["Location"]).query)[
                    "ticket"
                ][0]
                shifted = int(time.time()) + delta
                with patch(
                    "api.services.oauth_handoff.time.time", return_value=shifted
                ):
                    res = self.moments_client.get(
                        "/api/auth/oauth/handoff/complete",
                        {"ticket": tk},
                        HTTP_HOST=MOMENTS_HOST,
                    )
                self.assertEqual(res.status_code, 302)
                self.assertEqual(res["Location"], "/?oauth_error=session_expired")

    def test_handoff_login_rejects_non_auth_origin(self):
        start_response = self._start_handoff(return_to="/")
        handoff_id = parse_qs(urlsplit(start_response["Location"]).query)["handoff_id"][
            0
        ]

        wrong_host_response = self._relay_login(
            handoff_id,
            host=MOMENTS_HOST,
            client=self.moments_client,
        )
        self.assertEqual(wrong_host_response.status_code, 302)
        self.assertEqual(wrong_host_response["Referrer-Policy"], "no-referrer")
        self.assertEqual(
            wrong_host_response["Location"],
            f"http://{BLOG_HOST}{reverse('login')}?oauth_error=invalid_request",
        )

    @override_settings(
        SESSION_COOKIE_SECURE=True,
        OAUTH_HANDOFF_AUTH_ORIGIN=f"https://{BLOG_HOST}:8443",
        OAUTH_HANDOFF_ALLOWED_ORIGINS=[f"https://{MOMENTS_HOST}:9443"],
    )
    def test_https_forwarded_headers_non_default_ports_and_secure_cookie(self):
        extra = {"HTTP_X_FORWARDED_PROTO": "https"}
        start = self._start_handoff(
            return_to="/secure",
            host=f"{MOMENTS_HOST}:9443",
            extra=extra,
        )
        self.assertEqual(start.status_code, 302)
        _, bind_cookie = self._binding_cookie_entry(start)
        self.assertTrue(bind_cookie["secure"])

        handoff_id = parse_qs(urlsplit(start["Location"]).query)["handoff_id"][0]
        login = self._relay_login(
            handoff_id,
            host=f"{BLOG_HOST}:8443",
            extra=extra,
        )
        self.assertEqual(login.status_code, 302)
        state = parse_qs(urlsplit(login["Location"]).query)["state"][0]
        cb = self._relay_callback(
            state,
            host=f"{BLOG_HOST}:8443",
            extra=extra,
        )
        self.assertEqual(cb.status_code, 302)
        ticket = parse_qs(urlsplit(cb["Location"]).query)["ticket"][0]

        complete = self.moments_client.get(
            "/api/auth/oauth/handoff/complete",
            {"ticket": ticket},
            HTTP_HOST=f"{MOMENTS_HOST}:9443",
            **extra,
        )
        self.assertEqual(complete.status_code, 302)
        self.assertEqual(complete["Location"], "/secure")


class OAuthHandoffUnitAndCheckTest(SimpleTestCase):
    def test_normalize_origin_fails_closed_on_malformed_inputs(self):
        for bad in (
            "",
            "   ",
            "https://[broken",
            "https://example.com:0",
            "https://example.com:99999",
            "https://user:pass@example.com",
            "https://example.com/path",
            "ftp://example.com",
            "https://bad host.example",
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(OAuthHandoff.normalize_origin(bad))

        self.assertEqual(
            OAuthHandoff.normalize_origin("HTTPS://Example.COM:443/"),
            "https://example.com",
        )
        self.assertEqual(
            OAuthHandoff.normalize_origin("http://[::1]:8000"),
            "http://[::1]:8000",
        )

    @override_settings(
        OAUTH_HANDOFF_AUTH_ORIGIN="https://blog.example.com",
        OAUTH_HANDOFF_ALLOWED_ORIGINS=["https://blog.example.com:8443", "https://[bad"],
    )
    def test_system_check_flags_invalid_and_overlapping_origins(self):
        errors = check_oauth_handoff_settings(None)
        ids = {e.id for e in errors}
        self.assertEqual(ids, {"api.E002", "api.E003"})

    @override_settings(
        DEBUG=False,
        SESSION_COOKIE_SECURE=False,
        CSRF_COOKIE_SECURE=False,
        OAUTH_HANDOFF_AUTH_ORIGIN="http://blog.example.com",
        OAUTH_HANDOFF_ALLOWED_ORIGINS=["http://moments.other.tld"],
    )
    def test_deploy_check_requires_https_and_secure_cookies(self):
        errors = check_oauth_handoff_deploy_settings(None)
        ids = {e.id for e in errors}
        self.assertEqual(ids, {"api.E004", "api.E005", "api.E006"})


class OAuthHandoffRedisAtomicityTest(SimpleTestCase):
    def test_concurrent_one_time_consumption_has_single_winner_on_redis(self):
        created_keys: list[str] = []

        async def run_concurrency_check():
            now = int(time.time())
            cases = [
                (
                    "init",
                    secrets.token_urlsafe(32),
                    OAuthHandoff.store_init,
                    OAuthHandoff.take_init,
                    {
                        "provider_key": "github",
                        "target_origin": f"http://{MOMENTS_HOST}",
                        "return_path": "/",
                        "binding_id": secrets.token_hex(8),
                        "bind_hash": "h",
                        "created_at": now,
                    },
                ),
                (
                    "state",
                    f"{OAuthHandoff.STATE_PREFIX}{secrets.token_urlsafe(32)}",
                    OAuthHandoff.store_state,
                    OAuthHandoff.take_state,
                    {
                        "provider_key": "github",
                        "code_verifier": "v",
                        "redirect_uri": f"http://{BLOG_HOST}/cb",
                        "target_origin": f"http://{MOMENTS_HOST}",
                        "return_path": "/",
                        "binding_id": secrets.token_hex(8),
                        "bind_hash": "h",
                        "created_at": now,
                    },
                ),
                (
                    "ticket",
                    secrets.token_urlsafe(32),
                    OAuthHandoff.store_ticket,
                    OAuthHandoff.take_ticket,
                    {
                        "identity_id": 1,
                        "target_origin": f"http://{MOMENTS_HOST}",
                        "return_path": "/",
                        "binding_id": secrets.token_hex(8),
                        "bind_hash": "h",
                        "created_at": now,
                    },
                ),
            ]
            for namespace, token, store_fn, take_fn, payload in cases:
                created_keys.extend(OAuthHandoff._cache_keys(namespace, token))
                await store_fn(token, payload)
                results = await asyncio.gather(*(take_fn(token) for _ in range(10)))
                winners = [item for item in results if item is not None]
                self.assertEqual(len(winners), 1, f"Expected 1 winner for {namespace}")

        try:
            async_to_sync(run_concurrency_check)()
        finally:
            if created_keys:
                cache.delete_many(created_keys)
