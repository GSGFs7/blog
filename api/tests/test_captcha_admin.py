from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.plugins.otp_totp.models import TOTPDevice

from api.models import Captcha


@override_settings(SECURE_SSL_REDIRECT=False)
class CaptchaAdminTest(TestCase):
    def setUp(self):
        self.url = reverse("admin:captcha")
        self.user = get_user_model().objects.create_user(
            username="comment-admin", is_staff=True, is_superuser=True
        )
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.user)

    def mark_verified(self):
        device = TOTPDevice.objects.create(user=self.user, name="admin", confirmed=True)
        session = self.client.session
        session[DEVICE_ID_SESSION_KEY] = device.persistent_id
        session.save()

    def post_settings(self, data):
        response = self.client.get(self.url)
        self.assertContains(response, "<h1>Captcha</h1>", html=True)
        self.assertTemplateUsed(response, "admin/includes/fieldset.html")
        payload = {"anonymous_mode": "pow"} | data
        return self.client.post(
            self.url,
            payload,
            headers={"X-CSRFToken": self.client.cookies["csrftoken"].value},
        )

    def test_requires_otp_verified_superuser(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.mark_verified()
        self.user.is_superuser = False
        self.user.save(update_fields=["is_superuser"])
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_saves_single_configuration(self):
        self.mark_verified()
        default = Captcha.current()
        self.assertFalse(default.allow_comments)
        self.assertFalse(default.allow_anonymous)

        self.assertEqual(self.client.post(self.url, {"mode": "none"}).status_code, 403)
        self.assertRedirects(
            self.post_settings(
                {
                    "allow_comments": "on",
                    "mode": "none",
                    "allow_anonymous": "",
                    "anonymous_mode": "none",
                    "anonymous_require_review": "on",
                }
            ),
            self.url,
        )
        current = Captcha.objects.get()
        self.assertTrue(current.allow_comments)
        self.assertEqual(current.mode, "none")
        self.assertFalse(current.allow_anonymous)
        self.assertEqual(current.anonymous_mode, "none")
        self.assertTrue(current.anonymous_require_review)

        self.assertRedirects(
            self.post_settings(
                {
                    "allow_comments": "",
                    "mode": "pow",
                    "allow_anonymous": "on",
                    "anonymous_mode": "pow",
                    "anonymous_require_review": "",
                }
            ),
            self.url,
        )
        current.refresh_from_db()
        self.assertFalse(current.allow_comments)
        self.assertEqual(current.mode, "pow")
        self.assertTrue(current.allow_anonymous)
        self.assertEqual(current.anonymous_mode, "pow")
        self.assertFalse(current.anonymous_require_review)

    def test_turnstile_requires_a_server_secret(self):
        self.mark_verified()
        data = {
            "mode": "turnstile",
            "turnstile_site_key": "site-key",
            "turnstile_hostnames": "BLOG.example.com",
        }
        response = self.post_settings(data)
        self.assertFormError(
            response.context["form"],
            "turnstile_secret",
            "Required when Cloudflare Turnstile is enabled.",
        )
        self.assertFalse(Captcha.objects.exists())

    def test_anonymous_turnstile_validates_config_and_preserves_secret(self):
        self.mark_verified()
        response = self.post_settings(
            {
                "mode": "none",
                "anonymous_mode": "turnstile",
                "turnstile_site_key": "",
                "turnstile_secret": "",
                "turnstile_hostnames": "",
            }
        )
        for field in (
            "turnstile_site_key",
            "turnstile_secret",
            "turnstile_hostnames",
        ):
            self.assertFormError(
                response.context["form"],
                field,
                "Required when Cloudflare Turnstile is enabled.",
            )
        self.assertFalse(Captcha.objects.exists())

        response = self.post_settings(
            {
                "mode": "none",
                "allow_anonymous": "on",
                "anonymous_mode": "turnstile",
                "turnstile_site_key": "anon-site-key",
                "turnstile_secret": "anon-secret",
                "turnstile_hostnames": "blog.example.com",
            }
        )
        self.assertRedirects(response, self.url)
        current = Captcha.objects.get()
        self.assertEqual(current.mode, "none")
        self.assertEqual(current.anonymous_mode, "turnstile")
        self.assertEqual(current.turnstile_secret, "anon-secret")

        response = self.post_settings(
            {
                "mode": "none",
                "allow_anonymous": "on",
                "anonymous_mode": "turnstile",
                "turnstile_site_key": "anon-site-key",
                "turnstile_secret": "",
                "turnstile_hostnames": "blog.example.com",
            }
        )
        self.assertRedirects(response, self.url)
        current.refresh_from_db()
        self.assertEqual(current.turnstile_secret, "anon-secret")

    def test_turnstile_secret_is_encrypted_and_write_only(self):
        self.mark_verified()
        data = {
            "mode": "turnstile",
            "turnstile_site_key": "site-key",
            "turnstile_hostnames": "BLOG.example.com",
        }
        self.assertNotContains(
            self.client.get(self.url), "Leave blank to keep the current secret."
        )
        secret = "configured-secret"
        response = self.post_settings(data | {"turnstile_secret": secret})
        self.assertRedirects(response, self.url)
        current = Captcha.objects.get()
        self.assertEqual(current.mode, "turnstile")
        self.assertEqual(current.turnstile_hostnames, "blog.example.com")
        self.assertEqual(current.turnstile_secret, secret)
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT turnstile_secret FROM api_captcha WHERE id = %s", [current.pk]
            )
            ciphertext = cursor.fetchone()[0]
        self.assertTrue(ciphertext)
        self.assertNotEqual(ciphertext, secret)
        page = self.client.get(self.url)
        self.assertNotContains(page, secret)
        self.assertContains(page, "Leave blank to keep the current secret.")

        response = self.post_settings(data | {"turnstile_secret": ""})
        self.assertRedirects(response, self.url)
        current.refresh_from_db()
        self.assertEqual(current.turnstile_secret, secret)

        response = self.post_settings(data | {"turnstile_secret": "replacement-secret"})
        self.assertRedirects(response, self.url)
        current.refresh_from_db()
        self.assertEqual(current.turnstile_secret, "replacement-secret")

    def test_turnstile_hostnames_validation_and_normalization(self):
        self.mark_verified()
        base = {
            "mode": "turnstile",
            "turnstile_site_key": "site-key",
            "turnstile_secret": "configured-secret",
        }
        invalid_hostnames = (
            "https://blog.example.com",
            "blog.example.com:8443",
            "not a host",
        )
        for invalid in invalid_hostnames:
            response = self.post_settings(base | {"turnstile_hostnames": invalid})
            self.assertIn("turnstile_hostnames", response.context["form"].errors)

        raw_hostnames = " BLOG.example.com, sub.example.com , blog.example.com "
        response = self.post_settings(base | {"turnstile_hostnames": raw_hostnames})
        self.assertRedirects(response, self.url)
        self.assertEqual(
            Captcha.objects.get().turnstile_hostnames,
            "blog.example.com,sub.example.com",
        )

        with override_settings(DEBUG=True):
            response = self.post_settings(
                base | {"turnstile_hostnames": "localhost, 127.0.0.1"}
            )
            self.assertRedirects(response, self.url)
            self.assertEqual(
                Captcha.objects.get().turnstile_hostnames,
                "localhost,127.0.0.1",
            )
