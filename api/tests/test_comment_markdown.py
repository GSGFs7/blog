import io
import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.contrib import admin
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import Client, RequestFactory, TestCase, override_settings
from django.utils import timezone
from django.utils.crypto import get_random_string
from markdown_it_rs_py import CommentImage, CommentLink, CommentRenderPlan

from api.admin import CommentAdmin
from api.auth import create_client_token
from api.markdown import CommentMarkdown, CommentRenderError, CommentTooComplexError
from api.models import (
    ApiClient,
    ApiClientCredential,
    Captcha,
    Comment,
    Guest,
    OAuthIdentity,
    OAuthProvider,
    Post,
)
from api.services.oauth_session import OAUTH_IDENTITY_SESSION_KEY


@override_settings(
    SECURE_SSL_REDIRECT=False,
    CSRF_TRUSTED_ORIGINS=["https://blog.example.com"],
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "comment-markdown-tests",
        }
    },
)
class CommentMarkdownTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.post = Post.objects.create(
            title="Markdown comment post",
            content="Body",
            slug="markdown-comment-post",
            status="published",
        )
        cls.guest = Guest.objects.create(
            name="Markdown Guest",
            email="md-guest@example.com",
        )
        provider = OAuthProvider.objects.create(
            provider_key="md-provider",
            name="MD Provider",
            client_id="cid",
            client_secret="csec",
            authorization_url="https://oauth.example/auth",
            token_url="https://oauth.example/token",
            userinfo_url="https://oauth.example/user",
        )
        cls.identity = OAuthIdentity.objects.create(
            guest=cls.guest,
            provider=provider,
            user_id="md-user-1",
        )
        cls.api_client = ApiClient.objects.create(
            client_id="md-client", scopes=["comment:create"]
        )
        cls.credential = ApiClientCredential.objects.create(
            client=cls.api_client, kid="md-kid", secret="md-secret"
        )

    def setUp(self):
        cache.clear()
        Captcha.objects.update_or_create(pk=1, defaults={"mode": Captcha.Mode.NONE})

    def _browser_client(self):
        client = Client(enforce_csrf_checks=True)
        session = client.session
        session[OAUTH_IDENTITY_SESSION_KEY] = self.identity.pk
        session.save()
        csrf_token = get_random_string(32)
        client.cookies[settings.CSRF_COOKIE_NAME] = csrf_token
        return client, {"X-CSRFToken": csrf_token}

    def _api_headers(self):
        token = create_client_token(
            self.api_client.client_id, self.credential.kid, self.credential.secret
        )
        return {"Authorization": f"Bearer {token}"}

    def test_wrapper_distinguishes_origins_code_links_and_images(self):
        plan = CommentMarkdown.prepare(
            "看 [站内](/posts/1) [同源](https://blog.example.com/posts/2) "
            "[外链](https://external.example/x) "
            "代码 `https://in-code.example` "
            "图片 ![图说](https://img.example/a.png)"
        )
        self.assertIsInstance(plan, CommentRenderPlan)
        self.assertIsInstance(plan.links[0], CommentLink)
        self.assertTrue(plan.has_content)
        self.assertEqual(len(plan.images), 1)
        self.assertIsInstance(plan.images[0], CommentImage)
        self.assertEqual(plan.images[0].url, "https://img.example/a.png")
        self.assertEqual(plan.images[0].alt, "图说")
        html = plan.finish()
        with self.assertRaises(RuntimeError):
            plan.finish()
        self.assertIn('<a href="/posts/1">站内</a>', html)
        self.assertIn('<a href="https://blog.example.com/posts/2">同源</a>', html)
        self.assertIn(
            '<a href="https://external.example/x" '
            'rel="nofollow ugc noopener noreferrer">外链</a>',
            html,
        )
        self.assertNotIn("<img", html)
        self.assertIn("图说", html)
        self.assertEqual(
            [(link.url, link.is_external) for link in plan.links],
            [
                ("/posts/1", False),
                ("https://blog.example.com/posts/2", False),
                ("https://external.example/x", True),
            ],
        )
        self.assertIn("https://in-code.example", plan.code_text)
        self.assertNotIn("https://in-code.example", plan.prose_text)
        self.assertIn("https://in-code.example", plan.plain_text)

    def test_finish_only_renders_explicitly_resolved_images(self):
        src = (
            '![**图** & "说明"](https://img.example/a.png) '
            "![缺失](/missing.png) ![无效](/invalid.png) "
            "![重复](https://img.example/a.png)"
        )
        plan = CommentMarkdown.prepare(src)
        self.assertEqual(len(plan.images), 4)
        html = plan.finish(
            {
                "https://img.example/a.png": {
                    "src": "/media/mirror/a.webp",
                    "width": 120,
                    "height": 80,
                },
                "/invalid.png": {"src": "//external.example/a.png"},
            }
        )
        self.assertEqual(html.count('<img src="/media/mirror/a.webp"'), 2)
        self.assertIn('alt="图 &amp; &quot;说明&quot;"', html)
        self.assertIn('width="120" height="80"', html)
        self.assertIn('alt="重复"', html)
        self.assertIn("缺失 无效", html)
        self.assertNotIn("example", html)
        self.assertNotIn("<img", CommentMarkdown.render(src))

    def test_legacy_backfill_entities_compatibility_and_no_reparse_on_read(self):
        raw_md = (
            "**加粗** & <script>alert(1)</script> &amp; &#x3C;b&#x3E;\n"
            "第二行 [外链](https://example.org/p) ||秘密||"
        )
        legacy = Comment.objects.create(
            post=self.post,
            guest=self.guest,
            content=raw_md,
        )
        original_updated_at = legacy.updated_at

        with patch("api.markdown.comment.MarkdownIt") as native_renderer:
            response = self.client.get(f"/api/comment/{legacy.pk}")
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertEqual(payload["content_html"], payload["content"])
            self.assertNotIn("<script>", payload["content_html"])
            self.assertIn(
                "&lt;script&gt;alert(1)&lt;/script&gt;", payload["content_html"]
            )
            self.assertIn("**加粗**", payload["content_html"])
            native_renderer.prepare_comment.assert_not_called()

        dry_out = io.StringIO()
        call_command("rebuild_comment_html", "--dry-run", stdout=dry_out)
        self.assertIn("[dry-run]", dry_out.getvalue())
        self.assertIn("rebuilt=1, skipped=0, failed=0", dry_out.getvalue())
        legacy.refresh_from_db()
        self.assertEqual(legacy.render_version, 0)
        self.assertEqual(legacy.content_html, "")

        out = io.StringIO()
        call_command("rebuild_comment_html", stdout=out)
        self.assertIn("rebuilt=1, skipped=0, failed=0", out.getvalue())
        legacy.refresh_from_db()
        self.assertEqual(legacy.content, raw_md)
        self.assertEqual(legacy.render_version, CommentMarkdown.VERSION)
        self.assertEqual(legacy.updated_at, original_updated_at)
        self.assertIn("<strong>加粗</strong>", legacy.content_html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", legacy.content_html)
        self.assertIn("&lt;b&gt;", legacy.content_html)
        self.assertIn("<br>", legacy.content_html)
        self.assertIn('<span class="heimu">秘密</span>', legacy.content_html)
        self.assertIn(
            'rel="nofollow ugc noopener noreferrer"',
            legacy.content_html,
        )

        # Idempotent repeat run
        repeat_out = io.StringIO()
        call_command("rebuild_comment_html", stdout=repeat_out)
        self.assertIn("rebuilt=0, skipped=0, failed=0", repeat_out.getvalue())

        # Read endpoints never re-parse Markdown and serve legacy content alias
        with patch("api.markdown.comment.MarkdownIt") as native_renderer:
            with self.assertNumQueries(2):
                list_resp = self.client.get(f"/api/comment/post/{self.post.pk}/all")
            self.assertEqual(list_resp.status_code, 200)
            item = list_resp.json()["comments"][0]
            self.assertEqual(item["content_html"], legacy.content_html)
            self.assertEqual(item["content"], legacy.content_html)

            with self.assertNumQueries(1):
                detail_resp = self.client.get(f"/api/comment/{legacy.pk}")
            self.assertEqual(detail_resp.status_code, 200)
            self.assertEqual(detail_resp.json()["content_html"], legacy.content_html)
            self.assertEqual(detail_resp.json()["content"], legacy.content_html)
            native_renderer.prepare_comment.assert_not_called()

        # Retiring old render_version falls back to escaped raw content
        with override_settings(
            MIN_TRUSTED_COMMENT_RENDER_VERSION=CommentMarkdown.VERSION + 1
        ):
            retired_resp = self.client.get(f"/api/comment/{legacy.pk}")
            self.assertEqual(retired_resp.status_code, 200)
            retired_payload = retired_resp.json()
            self.assertEqual(
                retired_payload["content_html"], retired_payload["content"]
            )
            self.assertNotIn("<strong>", retired_payload["content_html"])
            self.assertNotIn("<script>", retired_payload["content_html"])
            self.assertIn("&lt;script&gt;", retired_payload["content_html"])

        # Deleted comment still returns empty string for both fields
        Comment.objects.filter(pk=legacy.pk).update(status=Comment.Status.DELETED)
        Comment.objects.create(
            post=self.post,
            guest=self.guest,
            root=legacy,
            reply_to=legacy,
            content="child",
            content_html="<p>child</p>\n",
            render_version=CommentMarkdown.VERSION,
        )
        tombstone = self.client.get(f"/api/comment/{legacy.pk}").json()
        self.assertEqual(tombstone["content"], "")
        self.assertEqual(tombstone["content_html"], "")

    def test_rebuild_command_filters_batches_concurrency_and_failures(self):
        c0 = Comment.objects.create(post=self.post, guest=self.guest, content="zero")
        c1 = Comment.objects.create(
            post=self.post,
            guest=self.guest,
            content="one",
            content_html="<p>stale</p>\n",
            render_version=1,
        )
        c2 = Comment.objects.create(post=self.post, guest=self.guest, content="two")
        c3 = Comment.objects.create(post=self.post, guest=self.guest, content="three")

        for bad_args in (
            ["--only-version", "0", "--force"],
            ["--max-version", "1", "--only-version", "0"],
            ["--only-version", "-1"],
            ["--batch-size", "0"],
            ["--limit", "-1"],
        ):
            with self.subTest(bad_args=bad_args):
                with self.assertRaises(CommandError):
                    call_command("rebuild_comment_html", *bad_args)

        out = io.StringIO()
        call_command(
            "rebuild_comment_html",
            "--only-version",
            "0",
            "--batch-size",
            "1",
            "--limit",
            "2",
            stdout=out,
        )
        self.assertIn("rebuilt=2, skipped=0, failed=0", out.getvalue())
        c0.refresh_from_db()
        c2.refresh_from_db()
        c3.refresh_from_db()
        self.assertEqual(c0.render_version, CommentMarkdown.VERSION)
        self.assertEqual(c2.render_version, CommentMarkdown.VERSION)
        self.assertEqual(c3.render_version, 0)

        # Concurrent edit protection + failure accounting
        c_fail = Comment.objects.create(
            post=self.post, guest=self.guest, content="boom"
        )
        real_render = CommentMarkdown.render

        def flaky_render(content, **kwargs):
            if content == "three":
                Comment.objects.filter(pk=c3.pk).update(
                    content="concurrently edited",
                    content_html="<p>concurrently edited</p>\n",
                    render_version=CommentMarkdown.VERSION,
                    updated_at=timezone.now() + timedelta(seconds=5),
                )
            if content == "boom":
                raise CommentRenderError("renderer down")
            return real_render(content, **kwargs)

        out2 = io.StringIO()
        err2 = io.StringIO()
        with patch.object(
            CommentMarkdown,
            "render",
            side_effect=flaky_render,
        ):
            call_command(
                "rebuild_comment_html",
                "--batch-size",
                "2",
                stdout=out2,
                stderr=err2,
            )
        self.assertIn("rebuilt=0, skipped=1, failed=1", out2.getvalue())
        self.assertIn(f"Failed comment={c_fail.pk}", err2.getvalue())

        c3.refresh_from_db()
        self.assertEqual(c3.content, "concurrently edited")
        self.assertEqual(c3.content_html, "<p>concurrently edited</p>\n")
        c_fail.refresh_from_db()
        self.assertEqual(c_fail.render_version, 0)

        # --max-version and --force rebuild stale version-1 HTML
        out3 = io.StringIO()
        call_command(
            "rebuild_comment_html",
            "--max-version",
            "1",
            "--batch-size",
            "2",
            stdout=out3,
        )
        c1.refresh_from_db()
        self.assertEqual(c1.content_html, "<p>one</p>\n")

        Comment.objects.filter(pk=c1.pk).update(content_html="<p>stale-again</p>\n")
        out4 = io.StringIO()
        call_command(
            "rebuild_comment_html", "--force", "--batch-size", "2", stdout=out4
        )
        c1.refresh_from_db()
        self.assertEqual(c1.content_html, "<p>one</p>\n")

    def test_rejects_comments_without_visible_text(self):
        browser, headers = self._browser_client()
        for content in (
            "![](/image.png)",
            "[ref]: https://example.com",
            "[](/post)",
            "\u200b",
            "\u2060",
            "**\u200d** &#8203;",
        ):
            with self.subTest(content=content):
                data = {"post_id": self.post.pk, "content": content}
                response = browser.post(
                    "/api/comment/browser/new",
                    data,
                    content_type="application/json",
                    headers=headers,
                )
                self.assertEqual(response.status_code, 400)
                response = self.client.post(
                    "/api/comment/new",
                    {**data, "provider_key": "md-provider", "user_id": "md-user-1"},
                    content_type="application/json",
                    headers=self._api_headers(),
                )
                self.assertEqual(response.status_code, 400)
                self.assertFalse(Comment.objects.exists())

    def test_write_routes_render_markdown_and_fail_closed_without_partial_save(self):
        browser, headers = self._browser_client()

        # Browser normal markdown (no pre-escaping, entities preserved)
        resp = browser.post(
            "/api/comment/browser/new",
            {"post_id": self.post.pk, "content": "**bold** & <i>raw</i>"},
            content_type="application/json",
            headers=headers,
        )
        self.assertEqual(resp.status_code, 201)
        created = Comment.objects.get(pk=resp.json()["id"])
        self.assertEqual(created.content, "**bold** & <i>raw</i>")
        self.assertEqual(
            created.content_html,
            "<p><strong>bold</strong> &amp; &lt;i&gt;raw&lt;/i&gt;</p>\n",
        )
        self.assertEqual(created.render_version, CommentMarkdown.VERSION)

        # Browser render failure -> 503, no partial save
        before_count = Comment.objects.count()
        with patch.object(
            CommentMarkdown,
            "arender",
            side_effect=CommentRenderError("unavailable"),
        ):
            with self.assertLogs("api.routers.comment", level="ERROR"):
                resp = browser.post(
                    "/api/comment/browser/new",
                    {"post_id": self.post.pk, "content": "will fail"},
                    content_type="application/json",
                    headers=headers,
                )
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(Comment.objects.count(), before_count)

        # Browser too complex -> 400, no partial save
        with patch.object(
            CommentMarkdown,
            "arender",
            side_effect=CommentTooComplexError("too big"),
        ):
            resp = browser.post(
                "/api/comment/browser/new",
                {"post_id": self.post.pk, "content": "too complex"},
                content_type="application/json",
                headers=headers,
            )
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Comment.objects.count(), before_count)

        # API Client normal markdown
        api_payload = {
            "provider_key": "md-provider",
            "user_id": "md-user-1",
            "post_id": self.post.pk,
            "content": "API `code` & [link](https://example.org)",
        }
        api_resp = self.client.post(
            "/api/comment/new",
            data=json.dumps(api_payload),
            headers=self._api_headers(),
            content_type="application/json",
        )
        self.assertEqual(api_resp.status_code, 200)
        api_comment = Comment.objects.get(pk=api_resp.json()["id"])
        self.assertEqual(api_comment.content, api_payload["content"])
        self.assertIn("<code>code</code>", api_comment.content_html)
        self.assertIn(
            'rel="nofollow ugc noopener noreferrer"', api_comment.content_html
        )
        self.assertEqual(api_comment.render_version, CommentMarkdown.VERSION)

        # API Client render failure -> 503, no partial save
        before_count = Comment.objects.count()
        with patch.object(
            CommentMarkdown,
            "arender",
            side_effect=CommentRenderError("unavailable"),
        ):
            with self.assertLogs("api.routers.comment", level="ERROR"):
                api_fail = self.client.post(
                    "/api/comment/new",
                    data=json.dumps(api_payload),
                    headers=self._api_headers(),
                    content_type="application/json",
                )
        self.assertEqual(api_fail.status_code, 503)
        self.assertEqual(Comment.objects.count(), before_count)

    def test_admin_syncs_html_on_add_and_content_edit_only(self):
        model_admin = CommentAdmin(Comment, admin.site)
        request = RequestFactory().post("/admin/api/comment/add/")
        request.user = SimpleNamespace(has_perm=lambda permission: True)
        FormClass = model_admin.get_form(request)

        # Add via Admin form
        add_form = FormClass(
            data={
                "post": str(self.post.pk),
                "guest": str(self.guest.pk),
                "author_name": "",
                "content": "**admin** & <tag>",
                "status": Comment.Status.PENDING,
                "moderation_reason": "",
                "user_agent": "unknown",
                "OS": "unknown",
                "platform": "unknown",
                "browser": "unknown",
                "browser_version": "unknown",
            }
        )
        empty_form = FormClass(data={**add_form.data, "content": "![](/image.png)"})
        self.assertFalse(empty_form.is_valid())
        self.assertIn("content", empty_form.errors)
        self.assertTrue(add_form.is_valid(), add_form.errors)
        obj = model_admin.save_form(request, add_form, change=False)
        model_admin.save_model(request, obj, add_form, change=False)
        obj.refresh_from_db()
        self.assertEqual(obj.content, "**admin** & <tag>")
        self.assertEqual(
            obj.content_html,
            "<p><strong>admin</strong> &amp; &lt;tag&gt;</p>\n",
        )
        self.assertEqual(obj.render_version, CommentMarkdown.VERSION)

        # Edit ONLY status -> must NOT re-render or alter content_html
        Comment.objects.filter(pk=obj.pk).update(
            content_html="<p>sentinel</p>\n",
            render_version=CommentMarkdown.VERSION,
        )
        obj.refresh_from_db()
        EditFormClass = model_admin.get_form(request, obj=obj)
        status_only_form = EditFormClass(
            data={
                "guest": str(self.guest.pk),
                "author_name": "",
                "content": obj.content,
                "status": Comment.Status.PUBLISHED,
                "moderation_reason": "approved",
                "user_agent": "unknown",
                "OS": "unknown",
                "platform": "unknown",
                "browser": "unknown",
                "browser_version": "unknown",
            },
            instance=obj,
        )
        with patch.object(CommentMarkdown, "render") as mock_render:
            self.assertTrue(status_only_form.is_valid(), status_only_form.errors)
            saved = model_admin.save_form(request, status_only_form, change=True)
            model_admin.save_model(request, saved, status_only_form, change=True)
            mock_render.assert_not_called()
        obj.refresh_from_db()
        self.assertEqual(obj.status, Comment.Status.PUBLISHED)
        self.assertEqual(obj.content_html, "<p>sentinel</p>\n")

        # Edit content -> syncs content_html
        content_edit_form = EditFormClass(
            data={
                "guest": str(self.guest.pk),
                "author_name": "",
                "content": "*edited* ~~old~~",
                "status": Comment.Status.PUBLISHED,
                "moderation_reason": "approved",
                "user_agent": "unknown",
                "OS": "unknown",
                "platform": "unknown",
                "browser": "unknown",
                "browser_version": "unknown",
            },
            instance=obj,
        )
        self.assertTrue(content_edit_form.is_valid(), content_edit_form.errors)
        saved = model_admin.save_form(request, content_edit_form, change=True)
        model_admin.save_model(request, saved, content_edit_form, change=True)
        obj.refresh_from_db()
        self.assertEqual(obj.content, "*edited* ~~old~~")
        self.assertEqual(
            obj.content_html,
            "<p><em>edited</em> <del>old</del></p>\n",
        )

        # Render failure in Admin form -> validation error, DB untouched
        failing_form = EditFormClass(
            data={
                "guest": str(self.guest.pk),
                "author_name": "",
                "content": "new content that fails",
                "status": Comment.Status.PUBLISHED,
                "moderation_reason": "approved",
                "user_agent": "unknown",
                "OS": "unknown",
                "platform": "unknown",
                "browser": "unknown",
                "browser_version": "unknown",
            },
            instance=obj,
        )
        with patch.object(
            CommentMarkdown,
            "render",
            side_effect=CommentRenderError("down"),
        ):
            with self.assertLogs("api.admin", level="ERROR"):
                self.assertFalse(failing_form.is_valid())
        self.assertIn("content", failing_form.errors)
        obj.refresh_from_db()
        self.assertEqual(obj.content, "*edited* ~~old~~")
