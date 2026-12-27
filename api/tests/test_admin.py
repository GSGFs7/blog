from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import call, patch

from django.contrib import admin, messages
from django.contrib.admin.utils import flatten_fieldsets
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.test import RequestFactory, TestCase, override_settings
from django.utils import timezone

from api.admin import (
    AnonymousCommentFilter,
    ApiClientAdmin,
    ApiClientCredentialInline,
    ApiClientCredentialInlineForm,
    CommentAdmin,
    CommentBlockAdmin,
    GuestAdmin,
    OAuthIdentityAdmin,
    PostAdmin,
)
from api.models import (
    ApiClient,
    ApiClientCredential,
    Comment,
    CommentBlock,
    Guest,
    OAuthIdentity,
    OAuthProvider,
    Post,
)
from api.tasks import regenerate_post_content_task


class TestPostAdmin(TestCase):
    def test_rerender_markdown_queues_only_selected_post_ids(self):
        first, second, _ = [
            Post.objects.create(title=f"Article {i}", content="Text") for i in range(3)
        ]
        selected = Post.objects.filter(pk__in=[first.pk, second.pk]).order_by("pk")
        model_admin = PostAdmin(Post, admin.site)
        request = RequestFactory().post("/admin/api/post/")
        with (
            patch("api.tasks.rerender_post_markdown_task.delay") as delay,
            patch.object(regenerate_post_content_task, "delay") as full,
            patch.object(model_admin, "message_user") as message_user,
            self.assertNumQueries(1),
        ):
            model_admin.rerender_markdown(request, selected)
        self.assertEqual(delay.call_args_list, [call(first.pk), call(second.pk)])
        full.assert_not_called()
        message_user.assert_called_once_with(
            request, "Queued Markdown rendering for 2 posts."
        )

    def test_regenerate_content_continues_after_queue_failure(self):
        first, second, _ = [
            Post.objects.create(title=f"Article {i}", content="Text") for i in range(3)
        ]
        selected = Post.objects.filter(pk__in=[first.pk, second.pk]).order_by("pk")
        model_admin = PostAdmin(Post, admin.site)
        request = RequestFactory().post("/admin/api/post/")
        with (
            patch(
                "api.tasks.regenerate_post_content_task.delay",
                side_effect=[ConnectionError(), None],
            ) as delay,
            patch.object(Post, "save") as save,
            patch.object(model_admin, "message_user") as message_user,
            self.assertLogs("api.admin", level="ERROR"),
        ):
            model_admin.regenerate_content(request, selected)
        self.assertEqual(delay.call_args_list, [call(first.pk), call(second.pk)])
        save.assert_not_called()
        message_user.assert_called_once_with(
            request,
            "Queued content regeneration for 1 post. Failed to queue 1 task.",
            messages.WARNING,
        )

    def test_regenerate_embeddings_only_queues_selected_posts(self):
        first, second, _ = [
            Post.objects.create(title=f"Article {i}", content="Text") for i in range(3)
        ]
        selected = Post.objects.filter(pk__in=[first.pk, second.pk]).order_by("pk")
        model_admin = PostAdmin(Post, admin.site)
        request = RequestFactory().post("/admin/api/post/")
        with (
            patch("api.tasks.generate_post_chunks_embedding_task.delay") as delay,
            patch.object(Post, "save") as save,
            patch.object(model_admin, "message_user") as message_user,
        ):
            model_admin.regenerate_embeddings(request, selected)
            self.assertEqual(delay.call_args_list, [call(first.pk), call(second.pk)])
            message_user.assert_called_once_with(
                request, "Queued embedding generation for 2 posts."
            )
            delay.reset_mock()
            message_user.reset_mock()
            delay.side_effect = [ConnectionError(), None]
            with self.assertLogs("api.admin", level="ERROR"):
                model_admin.regenerate_embeddings(request, selected)
            self.assertEqual(delay.call_args_list, [call(first.pk), call(second.pk)])
            message_user.assert_called_once_with(
                request,
                "Queued embedding generation for 1 post. Failed to queue 1 task.",
                messages.WARNING,
            )
            save.assert_not_called()

    def test_make_published_repairs_missing_html(self):
        post = Post.objects.create(title="Incomplete article", content="# Body")
        original_time = post.content_update_at
        selected = Post.objects.filter(pk=post.pk)
        selected.update(content_html=None)
        model_admin = PostAdmin(Post, admin.site)
        with patch.object(model_admin, "message_user"):
            model_admin.make_published(
                RequestFactory().post("/admin/api/post/"), selected
            )
        post.refresh_from_db()
        self.assertEqual(post.status, "published")
        self.assertIn("Body", post.content_html)
        self.assertEqual(post.content_update_at, original_time)

    def test_make_published_preserves_existing_publication_time(self):
        original_published_at = timezone.now() - timedelta(days=30)
        published_post = Post.objects.create(
            title="published post",
            content="published content",
            slug="published-post",
            status="published",
            published_at=original_published_at,
        )
        draft_post = Post.objects.create(
            title="draft post",
            content="draft content",
            slug="draft-post",
        )
        new_published_at = timezone.now()
        model_admin = PostAdmin(Post, admin.site)
        request = RequestFactory().post("/admin/api/post/")

        with (
            patch("api.admin.timezone.now", return_value=new_published_at),
            patch.object(model_admin, "message_user") as message_user,
        ):
            model_admin.make_published(
                request,
                Post.objects.filter(pk__in=[published_post.pk, draft_post.pk]),
            )

        published_post.refresh_from_db()
        draft_post.refresh_from_db()
        self.assertEqual(published_post.published_at, original_published_at)
        self.assertEqual(draft_post.status, "published")
        self.assertEqual(draft_post.published_at, new_published_at)
        message_user.assert_called_once_with(request, "Published 1 post.")

    def test_change_view_excludes_and_defers_content_html(self):
        post = Post.objects.create(
            title="Long html post",
            content="# Heading",
            slug="long-html-post",
        )
        Post.objects.filter(pk=post.pk).update(
            content_html="<p>sentinel-rendered-html</p>"
        )
        model_admin = PostAdmin(Post, admin.site)
        request = RequestFactory().get(f"/not-admin/api/post/{post.pk}/change/")
        request.user = SimpleNamespace(
            is_active=True, is_staff=True, is_superuser=True, has_perm=lambda _: True
        )

        self.assertNotIn("content_html", model_admin.get_readonly_fields(request, post))
        self.assertNotIn(
            "content_html",
            flatten_fieldsets(model_admin.get_fieldsets(request, post)),
        )
        form_class = model_admin.get_form(request, post)
        self.assertNotIn("content_html", form_class.base_fields)

        deferred_post = model_admin.get_queryset(request).get(pk=post.pk)
        self.assertIn("content_html", deferred_post.get_deferred_fields())

        form = form_class(
            data={
                "title": "Long html post updated",
                "content": "# Heading",
                "layout": post.layout,
                "status": post.status,
                "slug": post.slug,
                "view_count": post.view_count,
                "order": post.order,
            },
            instance=deferred_post,
        )
        self.assertTrue(form.is_valid(), form.errors)
        updated = model_admin.save_form(request, form, change=True)
        model_admin.save_model(request, updated, form, change=True)
        post.refresh_from_db()
        self.assertEqual(post.title, "Long html post updated")
        self.assertEqual(post.content_html, "<p>sentinel-rendered-html</p>")

        with (
            patch.object(model_admin, "message_user") as message_user,
            patch.object(regenerate_post_content_task, "delay") as delay,
        ):
            model_admin.regenerate_content(
                request, model_admin.get_queryset(request).filter(pk=post.pk)
            )
        delay.assert_called_once_with(post.pk)
        message_user.assert_called_once_with(
            request, "Queued content regeneration for 1 post."
        )
        post.refresh_from_db()
        self.assertEqual(post.content_html, "<p>sentinel-rendered-html</p>")
        regenerate_post_content_task(post.pk)
        post.refresh_from_db()
        self.assertIn("Heading", post.content_html)
        self.assertNotIn("sentinel-rendered-html", post.content_html)


class TestApiClientAdmin(TestCase):
    def test_credential_is_managed_only_through_client(self):
        self.assertNotIn(ApiClientCredential, admin.site._registry)
        self.assertEqual(ApiClientAdmin.inlines, [ApiClientCredentialInline])

    def test_add_client_creates_credential_and_shows_it_on_change(self):
        request = RequestFactory().post("/not-admin/api/apiclient/add/")
        client_admin = ApiClientAdmin(ApiClient, admin.site)
        client_form = client_admin.get_form(request)(
            data={"client_id": "new-client", "scopes": "[]"}
        )
        self.assertTrue(client_form.is_valid(), client_form.errors)
        client = client_admin.save_form(request, client_form, change=False)
        with patch.object(client_admin, "message_user") as message_user:
            client_admin.save_model(request, client, client_form, change=False)

        credential = client.credentials.get()
        self.assertTrue(credential.kid)
        self.assertTrue(credential.secret)
        self.assertIn(credential.kid, message_user.call_args.args[1])
        self.assertIn(credential.secret, message_user.call_args.args[1])
        fields = client_admin.get_fieldsets(request, client)[0][1]["fields"]
        self.assertNotIn("masked_secret", fields)
        self.assertEqual(len(client_admin.get_inlines(request, client)), 1)
        self.assertEqual(client_admin.get_inlines(request, None), [])

        client_admin.save_model(request, client, client_form, change=True)
        self.assertEqual(client.credentials.count(), 1)

    def test_inline_creates_updates_and_revokes_credentials(self):
        client = ApiClient.objects.create(client_id="inline-client")
        credential = ApiClientCredential.objects.create(
            client=client, kid="existing-key", secret="existing-secret"
        )
        self.assertFalse(
            ApiClientCredentialInlineForm(instance=credential).fields["revoke"].disabled
        )
        request = RequestFactory().post("/not-admin/api/apiclient/1/change/")
        request.user = SimpleNamespace(has_perm=lambda permission: True)
        client_admin = ApiClientAdmin(ApiClient, admin.site)
        inline = ApiClientCredentialInline(ApiClient, admin.site)
        formset_class = inline.get_formset(request, client)
        self.assertEqual(formset_class(instance=client).total_form_count(), 1)
        prefix = formset_class.get_default_prefix()
        expires_at = timezone.now() + timedelta(days=7)
        formset = formset_class(
            data={
                f"{prefix}-TOTAL_FORMS": "2",
                f"{prefix}-INITIAL_FORMS": "1",
                f"{prefix}-MIN_NUM_FORMS": "0",
                f"{prefix}-MAX_NUM_FORMS": "1000",
                f"{prefix}-0-id": str(credential.pk),
                f"{prefix}-0-description": "old integration",
                f"{prefix}-0-expires_at_0": expires_at.date().isoformat(),
                f"{prefix}-0-expires_at_1": expires_at.time().strftime("%H:%M:%S"),
                f"{prefix}-0-revoke": "on",
                f"{prefix}-1-description": "new integration",
                f"{prefix}-1-expires_at_0": expires_at.date().isoformat(),
                f"{prefix}-1-expires_at_1": expires_at.time().strftime("%H:%M:%S"),
            },
            instance=client,
            prefix=prefix,
        )
        self.assertTrue(formset.is_valid(), formset.errors)

        with patch.object(client_admin, "message_user") as message_user:
            client_admin.save_formset(request, None, formset, change=True)

        credential.refresh_from_db()
        self.assertEqual(credential.description, "old integration")
        self.assertIsNotNone(credential.revoked_at)
        self.assertIsNotNone(credential.expires_at)
        revoked_form = ApiClientCredentialInlineForm(instance=credential)
        self.assertTrue(revoked_form.fields["revoke"].disabled)
        self.assertTrue(revoked_form.fields["revoke"].initial)
        new_credential = client.credentials.exclude(pk=credential.pk).get()
        self.assertEqual(new_credential.description, "new integration")
        self.assertTrue(new_credential.kid)
        self.assertTrue(new_credential.secret)
        self.assertIn(new_credential.secret, message_user.call_args.args[1])

    def test_inline_creates_credential_without_expiration(self):
        client = ApiClient.objects.create(client_id="blank-inline-client")
        request = RequestFactory().post("/not-admin/api/apiclient/1/change/")
        request.user = SimpleNamespace(has_perm=lambda permission: True)
        client_admin = ApiClientAdmin(ApiClient, admin.site)
        inline = ApiClientCredentialInline(ApiClient, admin.site)
        formset_class = inline.get_formset(request, client)
        prefix = formset_class.get_default_prefix()
        self.assertEqual(formset_class(instance=client).total_form_count(), 0)
        formset = formset_class(
            data={
                f"{prefix}-TOTAL_FORMS": "2",
                f"{prefix}-INITIAL_FORMS": "0",
                f"{prefix}-MIN_NUM_FORMS": "0",
                f"{prefix}-MAX_NUM_FORMS": "1000",
            },
            instance=client,
            prefix=prefix,
        )
        self.assertTrue(formset.is_valid(), formset.errors)

        with patch.object(client_admin, "message_user") as message_user:
            client_admin.save_formset(request, None, formset, change=True)

        self.assertEqual(client.credentials.count(), 2)
        self.assertEqual(message_user.call_count, 2)
        self.assertTrue(all(item.secret for item in client.credentials.all()))
        self.assertTrue(all(not item.description for item in client.credentials.all()))

        unchanged_formset = formset_class(
            data={
                f"{prefix}-TOTAL_FORMS": "2",
                f"{prefix}-INITIAL_FORMS": "2",
                f"{prefix}-MIN_NUM_FORMS": "0",
                f"{prefix}-MAX_NUM_FORMS": "1000",
                **{
                    f"{prefix}-{index}-id": str(credential.pk)
                    for index, credential in enumerate(client.credentials.all())
                },
            },
            instance=client,
            prefix=prefix,
        )
        self.assertTrue(unchanged_formset.is_valid(), unchanged_formset.errors)
        client_admin.save_formset(request, None, unchanged_formset, change=True)
        self.assertEqual(client.credentials.count(), 2)


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "comment-admin-tests",
        }
    }
)
class TestCommentAdmin(TestCase):
    def setUp(self):
        cache.clear()
        self.post = Post.objects.create(
            title="admin comment post",
            content="content",
            slug="admin-comment-post",
            status="published",
        )
        self.guest = Guest.objects.create(
            name="OAuth Author",
            email="oauth@example.com",
        )
        self.model_admin = CommentAdmin(Comment, admin.site)
        self.request = RequestFactory().post("/admin/api/comment/")

    def test_moderation_action_permissions(self):
        change = "api.change_comment"
        delete = "api.delete_comment"
        add_block = "api.add_commentblock"
        change_block = "api.change_commentblock"
        moderation = {"approve_comments", "mark_as_spam", "mark_as_deleted"}
        for permissions, expected in [
            (set(), set()),
            ({delete}, set()),
            ({add_block, change_block}, set()),
            ({change, delete}, moderation),
            ({change, add_block}, moderation),
            ({change, change_block}, moderation),
            (
                {change, delete, add_block, change_block},
                moderation | {"mark_spam_and_block_ip"},
            ),
        ]:
            with self.subTest(permissions=permissions):
                granted = permissions | {"api.view_comment"}
                self.request.user = SimpleNamespace(
                    is_active=True,
                    is_staff=True,
                    is_superuser=False,
                    has_perm=granted.__contains__,
                )
                self.assertEqual(
                    set(self.model_admin.get_actions(self.request)), expected
                )

    def test_display_and_anonymous_filter(self):
        oauth_comment = Comment.objects.create(
            post=self.post, guest=self.guest, content="oauth"
        )
        named_anon = Comment.objects.create(
            post=self.post, guest=None, author_name="GuestName", content="anon1"
        )
        blank_anon = Comment.objects.create(
            post=self.post, guest=None, author_name="", content="anon2"
        )

        self.assertEqual(self.model_admin.author_display(oauth_comment), "OAuth Author")
        self.assertFalse(self.model_admin.is_anonymous_display(oauth_comment))
        self.assertEqual(self.model_admin.author_display(named_anon), "GuestName")
        self.assertTrue(self.model_admin.is_anonymous_display(named_anon))
        self.assertEqual(self.model_admin.author_display(blank_anon), "(Anonymous)")
        self.assertTrue(self.model_admin.is_anonymous_display(blank_anon))

        anon_filter = AnonymousCommentFilter(
            self.request, {"is_anonymous": ["yes"]}, Comment, self.model_admin
        )
        self.assertQuerySetEqual(
            anon_filter.queryset(self.request, Comment.objects.all()),
            [named_anon, blank_anon],
            ordered=False,
        )
        oauth_filter = AnonymousCommentFilter(
            self.request, {"is_anonymous": ["no"]}, Comment, self.model_admin
        )
        self.assertQuerySetEqual(
            oauth_filter.queryset(self.request, Comment.objects.all()),
            [oauth_comment],
            ordered=False,
        )

    def test_approve_and_mark_spam_actions(self):
        pending = Comment.objects.create(
            post=self.post,
            guest=None,
            content="pending",
            status=Comment.Status.PENDING,
            moderation_reason="contains link",
        )
        published = Comment.objects.create(
            post=self.post,
            guest=self.guest,
            content="published",
            status=Comment.Status.PUBLISHED,
        )

        with patch.object(self.model_admin, "message_user"):
            self.model_admin.approve_comments(
                self.request, Comment.objects.filter(pk=pending.pk)
            )
        pending.refresh_from_db()
        self.assertEqual(pending.status, Comment.Status.PUBLISHED)

        with patch.object(self.model_admin, "message_user"):
            self.model_admin.mark_as_spam(
                self.request, Comment.objects.filter(pk__in=[pending.pk, published.pk])
            )
        pending.refresh_from_db()
        published.refresh_from_db()
        self.assertEqual(pending.status, Comment.Status.SPAM)
        self.assertEqual(published.status, Comment.Status.SPAM)

        with patch.object(self.model_admin, "message_user"):
            self.model_admin.mark_as_deleted(
                self.request, Comment.objects.filter(pk=published.pk)
            )
        published.refresh_from_db()
        self.assertEqual(published.status, Comment.Status.DELETED)

    def test_comment_admin_is_moderation_only(self):
        other_guest = Guest.objects.create(
            name="Other Author",
            email="other@example.com",
        )
        comment = Comment.objects.create(
            post=self.post,
            guest=self.guest,
            author_name="",
            content="original content",
            content_html="<p>original content</p>\n",
            status=Comment.Status.PENDING,
        )
        superuser_request = RequestFactory().post(
            f"/admin/api/comment/{comment.pk}/change/"
        )
        superuser_request.user = SimpleNamespace(
            is_active=True,
            is_staff=True,
            is_superuser=True,
            has_perm=lambda _: True,
        )

        self.assertFalse(self.model_admin.has_add_permission(superuser_request))
        self.assertFalse(
            self.model_admin.has_delete_permission(superuser_request, comment)
        )
        self.assertNotIn(
            "delete_selected", self.model_admin.get_actions(superuser_request)
        )

        form_class = self.model_admin.get_form(superuser_request, comment)
        self.assertEqual(set(form_class.base_fields), {"status", "moderation_reason"})

        readonly = set(self.model_admin.get_readonly_fields(superuser_request, comment))
        all_fields = set(
            flatten_fieldsets(
                self.model_admin.get_fieldsets(superuser_request, comment)
            )
        )
        self.assertEqual(all_fields - readonly, {"status", "moderation_reason"})

        form = form_class(
            data={
                "status": Comment.Status.SPAM,
                "moderation_reason": "spam link",
                "content": "tampered content",
                "guest": str(other_guest.pk),
                "author_name": "Impersonator",
            },
            instance=comment,
        )
        self.assertTrue(form.is_valid(), form.errors)
        updated = self.model_admin.save_form(superuser_request, form, change=True)
        updated.content = "tampered in memory"
        updated.guest = other_guest
        updated.author_name = "Impersonator"
        self.model_admin.save_model(superuser_request, updated, form, change=True)

        comment.refresh_from_db()
        self.assertEqual(comment.status, Comment.Status.SPAM)
        self.assertEqual(comment.moderation_reason, "spam link")
        self.assertEqual(comment.content, "original content")
        self.assertEqual(comment.content_html, "<p>original content</p>\n")
        self.assertEqual(comment.guest_id, self.guest.pk)
        self.assertEqual(comment.author_name, "")

        with self.assertRaises(PermissionDenied):
            self.model_admin.save_model(
                superuser_request,
                Comment(post=self.post, guest=self.guest, content="forged"),
                None,
                change=False,
            )
        with self.assertRaises(PermissionDenied):
            self.model_admin.delete_model(superuser_request, comment)
        with self.assertRaises(PermissionDenied):
            self.model_admin.delete_queryset(
                superuser_request, Comment.objects.filter(pk=comment.pk)
            )

    def test_mark_spam_and_block_ip_filters_idempotent_and_invalidates_on_commit(self):
        oauth_with_hash = Comment.objects.create(
            post=self.post,
            guest=self.guest,
            content="oauth",
            ip_hash="oauth-hash",
        )
        anon_without_hash = Comment.objects.create(
            post=self.post,
            guest=None,
            content="anon no hash",
            ip_hash="",
        )
        anon_a1 = Comment.objects.create(
            post=self.post,
            guest=None,
            content="anon a1",
            status=Comment.Status.PENDING,
            ip_hash="hash-a",
        )
        anon_a2 = Comment.objects.create(
            post=self.post,
            guest=None,
            content="anon a2",
            status=Comment.Status.PENDING,
            ip_hash="hash-a",
        )
        expired_block = CommentBlock.objects.create(
            ip_hash="hash-expired",
            reason="old",
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        anon_expired = Comment.objects.create(
            post=self.post,
            guest=None,
            content="anon expired",
            status=Comment.Status.PENDING,
            ip_hash="hash-expired",
        )

        key_a = CommentBlock.cache_key("hash-a")
        key_expired = CommentBlock.cache_key("hash-expired")
        key_oauth = CommentBlock.cache_key("oauth-hash")
        cache.set(key_a, False, 60)
        cache.set(key_expired, False, 60)
        cache.set(key_oauth, False, 60)

        queryset = Comment.objects.filter(
            pk__in=[
                oauth_with_hash.pk,
                anon_without_hash.pk,
                anon_a1.pk,
                anon_a2.pk,
                anon_expired.pk,
            ]
        ).order_by("-pk")

        with patch.object(self.model_admin, "message_user") as message_user:
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                self.model_admin.mark_spam_and_block_ip(self.request, queryset)
                self.assertIs(cache.get(key_a), False)
                self.assertIs(cache.get(key_expired), False)

        message_user.assert_called_once_with(
            self.request, "Marked 5 comment(s) as spam and blocked 2 IP hash(es)."
        )
        for callback in callbacks:
            callback()

        self.assertIsNone(cache.get(key_a))
        self.assertIsNone(cache.get(key_expired))
        self.assertIs(cache.get(key_oauth), False)

        self.assertEqual(
            set(CommentBlock.objects.values_list("ip_hash", flat=True)),
            {"hash-a", "hash-expired"},
        )
        expired_block.refresh_from_db()
        self.assertIsNone(expired_block.expires_at)

        for comment in Comment.objects.filter(
            pk__in=[
                oauth_with_hash.pk,
                anon_without_hash.pk,
                anon_a1.pk,
                anon_a2.pk,
                anon_expired.pk,
            ]
        ):
            self.assertEqual(comment.status, Comment.Status.SPAM)

        # Idempotent on repeated execution
        cache.set(key_a, True, 60)
        with patch.object(self.model_admin, "message_user"):
            with self.captureOnCommitCallbacks(execute=True):
                self.model_admin.mark_spam_and_block_ip(self.request, queryset)
        self.assertIsNone(cache.get(key_a))
        self.assertEqual(CommentBlock.objects.filter(ip_hash="hash-a").count(), 1)

    def test_mark_spam_and_block_does_not_invalidate_cache_on_rollback(self):
        anon = Comment.objects.create(
            post=self.post, guest=None, content="rollback", ip_hash="hash-rb"
        )
        key = CommentBlock.cache_key("hash-rb")
        cache.set(key, False, 60)

        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                with patch.object(self.model_admin, "message_user"):
                    self.model_admin.mark_spam_and_block_ip(
                        self.request, Comment.objects.filter(pk=anon.pk)
                    )
                raise RuntimeError("abort")

        self.assertIs(cache.get(key), False)
        self.assertFalse(CommentBlock.objects.filter(ip_hash="hash-rb").exists())


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "comment-block-admin-tests",
        }
    }
)
class TestCommentBlockAdmin(TestCase):
    def setUp(self):
        cache.clear()
        self.block_admin = CommentBlockAdmin(CommentBlock, admin.site)
        self.request = RequestFactory().post("/admin/api/commentblock/")

    def test_registered_and_active_display(self):
        self.assertIn(CommentBlock, admin.site._registry)
        permanent = CommentBlock(ip_hash="h1")
        future = CommentBlock(
            ip_hash="h2", expires_at=timezone.now() + timedelta(hours=1)
        )
        past = CommentBlock(
            ip_hash="h3", expires_at=timezone.now() - timedelta(hours=1)
        )
        self.assertTrue(self.block_admin.is_active_display(permanent))
        self.assertTrue(self.block_admin.is_active_display(future))
        self.assertFalse(self.block_admin.is_active_display(past))

    def test_save_delete_and_bulk_delete_invalidate_cache_on_commit(self):
        block = CommentBlock(ip_hash="hash-1", reason="abuse")
        key1 = CommentBlock.cache_key("hash-1")
        key2 = CommentBlock.cache_key("hash-2")
        cache.set(key1, False, 60)

        with self.captureOnCommitCallbacks(execute=True):
            self.block_admin.save_model(self.request, block, form=None, change=False)
        self.assertIsNone(cache.get(key1))

        cache.set(key1, True, 60)
        cache.set(key2, False, 60)
        block.ip_hash = "hash-2"
        with self.captureOnCommitCallbacks(execute=True):
            self.block_admin.save_model(self.request, block, form=None, change=True)
        self.assertIsNone(cache.get(key1))
        self.assertIsNone(cache.get(key2))

        cache.set(key2, True, 60)
        with self.captureOnCommitCallbacks(execute=True):
            self.block_admin.delete_model(self.request, block)
        self.assertIsNone(cache.get(key2))

        block_a = CommentBlock.objects.create(ip_hash="hash-del-a", reason="a")
        block_b = CommentBlock.objects.create(ip_hash="hash-del-b", reason="b")
        key_a = CommentBlock.cache_key("hash-del-a")
        key_b = CommentBlock.cache_key("hash-del-b")
        cache.set(key_a, True, 60)
        cache.set(key_b, True, 60)

        with self.captureOnCommitCallbacks(execute=True):
            self.block_admin.delete_queryset(
                self.request,
                CommentBlock.objects.filter(pk__in=[block_a.pk, block_b.pk]),
            )
        self.assertIsNone(cache.get(key_a))
        self.assertIsNone(cache.get(key_b))


class TestGuestAdmin(TestCase):
    def setUp(self):
        self.guest = Guest.objects.create(
            name="Visitor",
            email="visitor@example.com",
            avatar_source_url="https://example.com/avatar.png",
            is_admin=False,
        )
        self.guest_admin = GuestAdmin(Guest, admin.site)

    def _request(self, *, is_superuser: bool, perms: set[str] | None = None):
        request = RequestFactory().post(f"/admin/api/guest/{self.guest.pk}/change/")
        granted = perms or set()
        request.user = SimpleNamespace(
            is_active=True,
            is_staff=True,
            is_superuser=is_superuser,
            has_perm=(lambda _: True) if is_superuser else granted.__contains__,
        )
        return request

    def test_superuser_can_only_toggle_is_admin(self):
        request = self._request(is_superuser=True)
        self.assertFalse(self.guest_admin.has_add_permission(request))
        self.assertTrue(self.guest_admin.has_change_permission(request, self.guest))
        self.assertFalse(self.guest_admin.has_delete_permission(request, self.guest))
        self.assertNotIn("delete_selected", self.guest_admin.get_actions(request))

        form_class = self.guest_admin.get_form(request, self.guest)
        self.assertEqual(set(form_class.base_fields), {"is_admin"})

        all_fields = set(
            flatten_fieldsets(self.guest_admin.get_fieldsets(request, self.guest))
        )
        readonly = set(self.guest_admin.get_readonly_fields(request, self.guest))
        self.assertEqual(all_fields - readonly, {"is_admin"})

        form = form_class(
            data={
                "is_admin": "on",
                "name": "Spoofed",
                "email": "spoofed@example.com",
            },
            instance=self.guest,
        )
        self.assertTrue(form.is_valid(), form.errors)
        updated = self.guest_admin.save_form(request, form, change=True)
        updated.name = "Spoofed in memory"
        updated.email = "spoofed@example.com"
        self.guest_admin.save_model(request, updated, form, change=True)

        self.guest.refresh_from_db()
        self.assertTrue(self.guest.is_admin)
        self.assertEqual(self.guest.name, "Visitor")
        self.assertEqual(self.guest.email, "visitor@example.com")

        with self.assertRaises(PermissionDenied):
            self.guest_admin.save_model(
                request,
                Guest(name="Fake", email="fake@example.com"),
                None,
                change=False,
            )
        with self.assertRaises(PermissionDenied):
            self.guest_admin.delete_model(request, self.guest)
        with self.assertRaises(PermissionDenied):
            self.guest_admin.delete_queryset(
                request, Guest.objects.filter(pk=self.guest.pk)
            )

    def test_non_superuser_staff_cannot_modify_guest_even_with_change_perm(self):
        request = self._request(
            is_superuser=False,
            perms={"api.view_guest", "api.change_guest", "api.delete_guest"},
        )
        self.assertFalse(self.guest_admin.has_add_permission(request))
        self.assertFalse(self.guest_admin.has_change_permission(request, self.guest))
        self.assertFalse(self.guest_admin.has_delete_permission(request, self.guest))
        self.assertIn(
            "is_admin", self.guest_admin.get_readonly_fields(request, self.guest)
        )
        with self.assertRaises(PermissionDenied):
            self.guest_admin.save_model(request, self.guest, None, change=True)


class TestOAuthIdentityAdmin(TestCase):
    def setUp(self):
        self.guest = Guest.objects.create(
            name="OAuth User",
            email="oauth-user@example.com",
        )
        self.provider = OAuthProvider.objects.create(
            provider_key="github",
            name="GitHub",
            client_id="cid",
            client_secret="csec",
            authorization_url="https://example.com/auth",
            token_url="https://example.com/token",
            userinfo_url="https://example.com/user",
        )
        self.identity = OAuthIdentity.objects.create(
            guest=self.guest,
            provider=self.provider,
            user_id="gh-42",
        )
        self.identity_admin = OAuthIdentityAdmin(OAuthIdentity, admin.site)

    def test_oauth_identity_admin_is_strictly_read_only(self):
        request = RequestFactory().post(
            f"/admin/api/oauthidentity/{self.identity.pk}/change/"
        )
        request.user = SimpleNamespace(
            is_active=True,
            is_staff=True,
            is_superuser=True,
            has_perm=lambda _: True,
        )

        self.assertFalse(self.identity_admin.has_add_permission(request))
        self.assertFalse(
            self.identity_admin.has_change_permission(request, self.identity)
        )
        self.assertFalse(
            self.identity_admin.has_delete_permission(request, self.identity)
        )
        self.assertNotIn("delete_selected", self.identity_admin.get_actions(request))

        all_fields = set(
            flatten_fieldsets(self.identity_admin.get_fieldsets(request, self.identity))
        )
        readonly = set(self.identity_admin.get_readonly_fields(request, self.identity))
        self.assertEqual(all_fields - readonly, set())

        with self.assertRaises(PermissionDenied):
            self.identity_admin.save_model(request, self.identity, None, change=True)
        with self.assertRaises(PermissionDenied):
            self.identity_admin.delete_model(request, self.identity)
        with self.assertRaises(PermissionDenied):
            self.identity_admin.delete_queryset(
                request, OAuthIdentity.objects.filter(pk=self.identity.pk)
            )
