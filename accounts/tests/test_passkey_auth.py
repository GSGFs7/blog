import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import SESSION_KEY, get_user_model
from django.core.cache import cache
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.oath import totp
from django_otp.plugins.otp_totp.models import TOTPDevice

from accounts.models import PasskeyDevice
from accounts.services.otp import usable_devices
from accounts.services.passkey import PasskeyService
from accounts.services.webauthn import WebAuthnError, b64url_decode
from accounts.services.webauthn.protocol import FLAG_BE, FLAG_UP, FLAG_UV
from accounts.tests.test_webauthn import (
    build_authentication_credential,
    build_registration_credential,
    cose_key_for_private_key,
)
from api.models import Guest, OAuthIdentity, OAuthProvider
from api.services.oauth_session import OAUTH_IDENTITY_SESSION_KEY

TEST_CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "passkey-auth-tests",
    },
    "image_metadata": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "passkey-image-metadata-tests",
    },
}


@override_settings(
    CACHES=TEST_CACHES,
    SECURE_SSL_REDIRECT=False,
    LOGIN_REDIRECT_URL="admin:index",
    WEBAUTHN_RP_ID="testserver",
    WEBAUTHN_EXPECTED_ORIGINS=["http://testserver"],
)
class PasskeyAuthenticationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="admin_user",
            password="correct-password",
            is_staff=True,
            is_superuser=True,
        )
        self.totp_device = TOTPDevice.objects.create(
            user=self.user,
            name="default",
            confirmed=True,
        )

    def _login_with_totp(self):
        self.client.force_login(self.user)
        session = self.client.session
        session[DEVICE_ID_SESSION_KEY] = self.totp_device.persistent_id
        session.save()

    def _current_totp_code(self) -> str:
        code = totp(
            self.totp_device.bin_key,
            self.totp_device.step,
            self.totp_device.t0,
            self.totp_device.digits,
        )
        return f"{code:0{self.totp_device.digits}d}"

    def _create_passkey(
        self,
        *,
        user=None,
        name: str = "Test Key",
        credential_id: bytes = b"cred-key-1",
        sign_count: int = 0,
    ):
        private_key = ec.generate_private_key(ec.SECP256R1())
        device = PasskeyDevice.objects.create(
            user=user or self.user,
            name=name,
            confirmed=True,
            credential_id=credential_id,
            public_key=cose_key_for_private_key(private_key),
            sign_count=sign_count,
            backup_eligible=True,
        )
        return device, private_key

    def test_only_one_concurrent_request_consumes_the_challenge(self):
        self.client.post(reverse("admin_passkey_options"))
        snapshot = dict(self.client.session)
        barrier = Barrier(2, timeout=5)

        def verify(_):
            request = RequestFactory().post(reverse("admin_passkey_verify"))
            request.session = snapshot.copy()
            barrier.wait()
            try:
                PasskeyService(request).complete_authentication({})
            except WebAuthnError as exc:
                return str(exc)

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(verify, range(2)))
        self.assertCountEqual(
            results,
            [
                "Missing passkey credential ID.",
                "Passkey login session expired. Please try again.",
            ],
        )

    def test_backup_state_can_change_but_eligibility_must_match(self):
        device, private_key = self._create_passkey()
        device.backup_state = True
        device.save(update_fields=["backup_state"])
        for flags, status in [
            (FLAG_UP | FLAG_UV, 400),
            (FLAG_UP | FLAG_UV | FLAG_BE, 200),
        ]:
            with self.subTest(flags=flags):
                options = self.client.post(reverse("admin_passkey_options")).json()[
                    "options"
                ]
                credential = build_authentication_credential(
                    private_key=private_key,
                    challenge=b64url_decode(options["challenge"]),
                    rp_id="testserver",
                    origin="http://testserver",
                    credential_id=bytes(device.credential_id),
                    flags=flags,
                    user_handle=str(self.user.pk).encode(),
                )
                result = self.client.post(
                    reverse("admin_passkey_verify"),
                    data={"credential": credential},
                    content_type="application/json",
                )
                self.assertEqual(result.status_code, status)
                device.refresh_from_db()
                self.assertTrue(device.backup_eligible)
                self.assertEqual(device.backup_state, status == 400)

    def test_passkey_only_password_login_requires_verification_before_setup(self):
        self.totp_device.delete()
        device, private_key = self._create_passkey()
        setup = reverse("accounts:setup")
        verify = reverse("accounts:verify")
        response = self.client.post(
            reverse("admin_login"),
            {
                "username": self.user.username,
                "password": "correct-password",
                "admin_next": setup,
            },
        )
        self.assertRedirects(response, verify, fetch_redirect_response=False)
        page = self.client.get(verify)
        self.assertContains(page, "data-passkey-button")
        self.assertContains(page, f'data-admin-next="{setup}"')
        self.assertContains(page, "csrfmiddlewaretoken")
        self.assertRedirects(
            self.client.get(setup), verify, fetch_redirect_response=False
        )
        self.assertRedirects(
            self.client.post(setup, {"token": "123456"}),
            verify,
            fetch_redirect_response=False,
        )
        self.assertEqual(self.client.get(reverse("accounts:qr")).status_code, 403)
        self.assertFalse(TOTPDevice.objects.filter(user=self.user).exists())
        self.assertNotIn(SESSION_KEY, self.client.session)

        options = self.client.post(
            reverse("admin_passkey_options"),
            {"admin_next": setup},
            content_type="application/json",
        ).json()["options"]
        credential = build_authentication_credential(
            private_key=private_key,
            challenge=b64url_decode(options["challenge"]),
            rp_id="testserver",
            origin="http://testserver",
            credential_id=bytes(device.credential_id),
            user_handle=str(self.user.pk).encode(),
        )
        result = self.client.post(
            reverse("admin_passkey_verify"),
            {"credential": credential},
            content_type="application/json",
        )
        self.assertEqual(result.json()["redirect_url"], setup)
        self.assertEqual(self.client.get(setup).status_code, 200)
        self.totp_device = TOTPDevice.objects.get(user=self.user, confirmed=False)
        self.assertEqual(self.client.get(reverse("accounts:qr")).status_code, 200)
        self.assertRedirects(
            self.client.post(setup, {"token": self._current_totp_code()}),
            reverse("admin:account_recovery_codes"),
            fetch_redirect_response=False,
        )
        self.totp_device.refresh_from_db()
        self.assertTrue(self.totp_device.confirmed)

    @override_settings(DEBUG=False, WEBAUTHN_RP_ID=None)
    def test_missing_rp_disables_login_and_registration(self):
        self.assertNotContains(self.client.get(reverse("login")), "data-passkey-button")
        for name in ("admin_passkey_options", "admin_passkey_verify"):
            self.assertEqual(self.client.post(reverse(name)).status_code, 404)
        self._login_with_totp()
        page = self.client.get(reverse("admin:account_security"))
        self.assertNotContains(page, reverse("admin:account_passkey_add"))
        for name in ("admin:account_passkey_add", "admin:account_passkey_register"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 404)
        for name in (
            "admin:account_passkey_register_options",
            "admin:account_passkey_register_verify",
        ):
            self.assertEqual(self.client.post(reverse(name)).status_code, 404)

    @override_settings(DEBUG=False, WEBAUTHN_EXPECTED_ORIGINS=[])
    def test_missing_origins_does_not_allow_passkey_only_account_to_reenroll(self):
        self.totp_device.delete()
        self._create_passkey()
        self.client.force_login(self.user)
        verify = reverse("accounts:verify")
        self.assertRedirects(
            self.client.get(reverse("login")), verify, fetch_redirect_response=False
        )
        self.assertRedirects(
            self.client.get(reverse("accounts:setup")),
            verify,
            fetch_redirect_response=False,
        )
        page = self.client.get(verify)
        self.assertContains(page, "Passkey sign-in is unavailable")
        self.assertNotContains(page, "data-passkey-button")
        self.assertFalse(TOTPDevice.objects.filter(user=self.user).exists())

    def test_passkey_list_remains_visible_without_totp(self):
        device, _ = self._create_passkey()
        self.totp_device.delete()
        self.client.force_login(self.user)
        session = self.client.session
        session[DEVICE_ID_SESSION_KEY] = device.persistent_id
        session.save()
        page = self.client.get(reverse("admin:account_security"))
        self.assertContains(page, device.name)
        self.assertContains(page, "(Current session)")
        self.assertContains(page, reverse("accounts:setup"))
        self.assertNotContains(page, reverse("admin:account_replace_authenticator"))
        self.assertNotContains(page, reverse("admin:account_passkey_add"))

    def test_admin_can_register_passkey_after_sensitive_verification(self):
        self._login_with_totp()

        self.assertRedirects(
            self.client.get(reverse("admin:account_passkey_register")),
            reverse("admin:account_passkey_add"),
            fetch_redirect_response=False,
        )
        self.assertEqual(
            self.client.post(
                reverse("admin:account_passkey_register_options")
            ).status_code,
            403,
        )

        auth_response = self.client.post(
            reverse("admin:account_passkey_add"),
            {
                "password": "correct-password",
                "device": self.totp_device.persistent_id,
                "token": self._current_totp_code(),
            },
        )
        self.assertRedirects(
            auth_response,
            reverse("admin:account_passkey_register"),
            fetch_redirect_response=False,
        )

        page = self.client.get(reverse("admin:account_passkey_register"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "data-admin-passkey-register")

        options_res = self.client.post(
            reverse("admin:account_passkey_register_options")
        )
        self.assertEqual(options_res.status_code, 200)
        options = options_res.json()["options"]
        challenge = b64url_decode(options["challenge"])

        private_key = ec.generate_private_key(ec.SECP256R1())
        credential = build_registration_credential(
            private_key=private_key,
            challenge=challenge,
            rp_id="testserver",
            origin="http://testserver",
            credential_id=b"registered-cred-1",
        )
        verify_res = self.client.post(
            reverse("admin:account_passkey_register_verify"),
            data=json.dumps({"credential": credential, "name": "MacBook Touch ID"}),
            content_type="application/json",
        )
        self.assertEqual(verify_res.status_code, 200)
        self.assertEqual(
            verify_res.json()["redirect_url"],
            reverse("admin:account_security"),
        )

        device = PasskeyDevice.objects.get(user=self.user)
        self.assertEqual(device.name, "MacBook Touch ID")
        self.assertEqual(bytes(device.credential_id), b"registered-cred-1")
        self.assertFalse(device.verify_token("123456"))

        security_page = self.client.get(reverse("admin:account_security"))
        self.assertContains(security_page, "MacBook Touch ID")

    def test_passkey_device_is_excluded_from_otp_usable_devices(self):
        self._create_passkey()
        devices = usable_devices(self.user)
        self.assertEqual(devices, [self.totp_device])

    def test_admin_can_sign_in_with_passkey_and_access_protected_routes(self):
        device, private_key = self._create_passkey(sign_count=2)

        provider = OAuthProvider.objects.create(
            provider_key="github",
            name="GitHub",
            client_id="cid",
            client_secret="csecret",
            authorization_url="https://oauth.example/auth",
            token_url="https://oauth.example/token",
            userinfo_url="https://oauth.example/user",
        )
        guest = Guest.objects.create(name="Guest")
        identity = OAuthIdentity.objects.create(
            guest=guest,
            provider=provider,
            user_id="guest-1",
        )
        session = self.client.session
        session[OAUTH_IDENTITY_SESSION_KEY] = identity.pk
        session.save()

        options_res = self.client.post(
            reverse("admin_passkey_options"),
            data=json.dumps({"admin_next": reverse("admin:account_security")}),
            content_type="application/json",
        )
        self.assertEqual(options_res.status_code, 200)
        challenge = b64url_decode(options_res.json()["options"]["challenge"])

        credential = build_authentication_credential(
            private_key=private_key,
            challenge=challenge,
            rp_id="testserver",
            origin="http://testserver",
            credential_id=bytes(device.credential_id),
            sign_count=3,
            user_handle=str(self.user.pk).encode("utf-8"),
        )
        verify_res = self.client.post(
            reverse("admin_passkey_verify"),
            data=json.dumps({"credential": credential}),
            content_type="application/json",
        )
        self.assertEqual(verify_res.status_code, 200)
        self.assertEqual(
            verify_res.json()["redirect_url"],
            reverse("admin:account_security"),
        )
        self.assertEqual(self.client.session[SESSION_KEY], str(self.user.pk))
        self.assertEqual(
            self.client.session[DEVICE_ID_SESSION_KEY],
            device.persistent_id,
        )
        self.assertNotIn(OAUTH_IDENTITY_SESSION_KEY, self.client.session)

        device.refresh_from_db()
        self.assertEqual(device.sign_count, 3)
        self.assertIsNotNone(device.last_used_at)

        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)
        self.assertEqual(self.client.get("/api/docs").status_code, 200)

        # Already verified admins get redirected to the requested admin_next.
        already_signed_in = self.client.post(
            reverse("admin_passkey_options"),
            data=json.dumps({"admin_next": reverse("admin:account_security")}),
            content_type="application/json",
        )
        self.assertEqual(already_signed_in.status_code, 200)
        self.assertEqual(
            already_signed_in.json()["redirect_url"],
            reverse("admin:account_security"),
        )

        # Replaying the same assertion after logout must fail (single-use challenge).
        self.client.logout()
        replay_res = self.client.post(
            reverse("admin_passkey_verify"),
            data=json.dumps({"credential": credential}),
            content_type="application/json",
        )
        self.assertEqual(replay_res.status_code, 400)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_passkey_login_rejects_non_staff_inactive_and_replayed_challenge(self):
        non_staff = get_user_model().objects.create_user(
            username="visitor",
            password="pw",
            is_staff=False,
        )
        device, private_key = self._create_passkey(
            user=non_staff,
            credential_id=b"visitor-cred",
        )

        options_res = self.client.post(reverse("admin_passkey_options"))
        challenge = b64url_decode(options_res.json()["options"]["challenge"])
        credential = build_authentication_credential(
            private_key=private_key,
            challenge=challenge,
            rp_id="testserver",
            origin="http://testserver",
            credential_id=bytes(device.credential_id),
            user_handle=str(non_staff.pk).encode("utf-8"),
        )
        verify_res = self.client.post(
            reverse("admin_passkey_verify"),
            data=json.dumps({"credential": credential}),
            content_type="application/json",
        )
        self.assertEqual(verify_res.status_code, 400)
        self.assertNotIn(SESSION_KEY, self.client.session)

        # Even if promoted to staff, replaying the consumed challenge fails.
        non_staff.is_staff = True
        non_staff.save(update_fields=["is_staff"])
        replay_res = self.client.post(
            reverse("admin_passkey_verify"),
            data=json.dumps({"credential": credential}),
            content_type="application/json",
        )
        self.assertEqual(replay_res.status_code, 400)
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_delete_passkey_blocks_removing_active_session_device(self):
        active_device, _ = self._create_passkey(
            name="Active Key",
            credential_id=b"active-cred",
        )
        other_device, _ = self._create_passkey(
            name="Backup Key",
            credential_id=b"backup-cred",
        )

        self.client.force_login(self.user)
        session = self.client.session
        session[DEVICE_ID_SESSION_KEY] = active_device.persistent_id
        session.save()

        self.client.post(
            reverse("admin:account_passkey_delete", args=[active_device.pk])
        )
        self.assertTrue(PasskeyDevice.objects.filter(pk=active_device.pk).exists())

        confirm_page = self.client.get(
            reverse("admin:account_passkey_delete", args=[other_device.pk])
        )
        self.assertEqual(confirm_page.status_code, 200)
        self.assertContains(confirm_page, "Remove passkey")

        unverified_delete = self.client.post(
            reverse("admin:account_passkey_delete", args=[other_device.pk])
        )
        self.assertEqual(unverified_delete.status_code, 200)
        self.assertTrue(PasskeyDevice.objects.filter(pk=other_device.pk).exists())

        verified_delete = self.client.post(
            reverse("admin:account_passkey_delete", args=[other_device.pk]),
            {
                "password": "correct-password",
                "device": self.totp_device.persistent_id,
                "token": self._current_totp_code(),
            },
        )
        self.assertRedirects(
            verified_delete,
            reverse("admin:account_security"),
            fetch_redirect_response=False,
        )
        self.assertFalse(PasskeyDevice.objects.filter(pk=other_device.pk).exists())

    @override_settings(PASSKEY_OPTIONS_THROTTLE_LIMIT=2)
    def test_passkey_options_endpoint_rate_limits_burst_requests(self):
        for _ in range(2):
            res = self.client.post(reverse("admin_passkey_options"))
            self.assertEqual(res.status_code, 200)

        throttled = self.client.post(reverse("admin_passkey_options"))
        self.assertEqual(throttled.status_code, 429)

    @override_settings(LOGIN_THROTTLE_ADDRESS_LIMIT=2)
    def test_passkey_login_throttles_after_repeated_failures(self):
        for _ in range(2):
            res = self.client.post(
                reverse("admin_passkey_verify"),
                data=json.dumps({"credential": {}}),
                content_type="application/json",
            )
            self.assertEqual(res.status_code, 400)

        locked_options = self.client.post(reverse("admin_passkey_options"))
        self.assertEqual(locked_options.status_code, 429)

        locked_verify = self.client.post(
            reverse("admin_passkey_verify"),
            data=json.dumps({"credential": {}}),
            content_type="application/json",
        )
        self.assertEqual(locked_verify.status_code, 429)

    def test_passkey_accepts_uint32_sign_count_above_signed_int32_max(self):
        high_sign_count = (1 << 31) + 42
        device, private_key = self._create_passkey(
            credential_id=b"high-counter-cred",
            sign_count=high_sign_count,
        )

        options_res = self.client.post(reverse("admin_passkey_options"))
        challenge = b64url_decode(options_res.json()["options"]["challenge"])
        credential = build_authentication_credential(
            private_key=private_key,
            challenge=challenge,
            rp_id="testserver",
            origin="http://testserver",
            credential_id=bytes(device.credential_id),
            sign_count=high_sign_count + 1,
            user_handle=str(self.user.pk).encode("utf-8"),
        )
        verify_res = self.client.post(
            reverse("admin_passkey_verify"),
            data=json.dumps({"credential": credential}),
            content_type="application/json",
        )
        self.assertEqual(verify_res.status_code, 200)
        device.refresh_from_db()
        self.assertEqual(device.sign_count, high_sign_count + 1)
