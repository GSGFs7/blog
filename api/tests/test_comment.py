import json
from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from api.auth import create_client_token
from api.models import (
    ApiClient,
    ApiClientCredential,
    Comment,
    Guest,
    OAuthIdentity,
    OAuthProvider,
    Post,
)
from media_service.models import MirroredImage


@override_settings(SECURE_SSL_REDIRECT=False)
class TestComment(TestCase):
    def setUp(self) -> None:
        self.post = Post.objects.create(
            title="comment test", content="comment test", slug="comment_test"
        )
        self.avatar = MirroredImage.objects.create(
            checksum="a" * 64,
            file=f"mirror/aa/aa/{'a' * 64}.webp",
            width=160,
            height=160,
            file_size=512,
        )
        self.guest = Guest.objects.create(
            name="test-user",
            email="test-user@example.com",
            avatar=self.avatar,
        )
        provider = OAuthProvider.objects.create(
            provider_key="myself",
            name="Myself",
            client_id="test-client",
            client_secret="test-secret",
            authorization_url="https://example.com/authorize",
            token_url="https://example.com/token",
            userinfo_url="https://example.com/userinfo",
        )
        OAuthIdentity.objects.create(
            guest=self.guest,
            provider=provider,
            user_id="114514",
        )
        self.api_client = ApiClient.objects.create(
            client_id="test-comment", scopes=["comment:create"]
        )
        self.credential = ApiClientCredential.objects.create(
            client=self.api_client, kid="comment-key", secret="comment-secret"
        )

    def test_new_comment_endpoint(self) -> None:
        data = {
            "provider_key": "myself",
            "user_id": "114514",
            "content": "test comment",
            "post_id": self.post.pk,
            "metadata": {
                "user_agent": "UA",
                "platform": "Linux",
                "browser": "firefox",
                "browser_version": "114",
                "OS": "ArchLinux",
            },
        }

        # unauthed test
        response = self.client.post(
            "/api/comment/new",
            data=json.dumps(data),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

        # authed test
        token = create_client_token(
            self.api_client.client_id, self.credential.kid, self.credential.secret
        )
        headers = {"Authorization": f"Bearer {token}"}
        with patch("api.tasks.mail_admins_task.delay") as notify:
            response = self.client.post(
                "/api/comment/new",
                data=json.dumps(data),
                headers=headers,
                content_type="application/json",
                # or use this replace 'headers=headers'
                # HTTP_AUTHORIZATION=f"Bearer {token}"
            )
            notify.assert_not_called()
        self.assertEqual(response.status_code, 200)
        created_comment = Comment.objects.latest("id")
        response_data = json.loads(response.content)
        self.assertEqual(response_data["id"], created_comment.pk)
        self.assertEqual(created_comment.status, Comment.Status.PUBLISHED)

    def test_get_all_comment_from_post_performance(self):
        # Create multiple comments
        for i in range(5):
            Comment.objects.create(
                content=f"test comment {i}",
                post=self.post,
                guest=self.guest,
            )

        # The number of queries should be constant regardless of the number of comments
        with self.assertNumQueries(2):
            response = self.client.get(f"/api/comment/post/{self.post.pk}/all")
            self.assertEqual(response.status_code, 200)
            response_data = json.loads(response.content)
            self.assertEqual(len(response_data["comments"]), 5)
            self.assertEqual(response_data["comments"][0]["avatar"], self.avatar.url)
            self.assertFalse(response_data["comments"][0]["is_anonymous"])

    def test_get_all_comment_from_non_existent_post(self):
        response = self.client.get("/api/comment/post/99999/all")
        self.assertEqual(response.status_code, 404)

        response = self.client.get("/api/comment/post/99999/ids")
        self.assertEqual(response.status_code, 404)

    def test_public_endpoints_hide_non_published_and_preserve_stable_order(self):
        base_time = timezone.now() - timedelta(hours=1)
        same_time_first = Comment.objects.create(
            content="anon named",
            post=self.post,
            guest=None,
            author_name="Visitor",
        )
        same_time_second = Comment.objects.create(
            content="anon blank",
            post=self.post,
            guest=None,
            author_name="",
        )
        later_id_earlier_time = Comment.objects.create(
            content="first by time",
            post=self.post,
            guest=self.guest,
        )
        pending_comment = Comment.objects.create(
            content="pending comment",
            post=self.post,
            guest=None,
            status=Comment.Status.PENDING,
            moderation_reason="manual review",
        )
        spam_comment = Comment.objects.create(
            content="spam comment",
            post=self.post,
            guest=None,
            status=Comment.Status.SPAM,
            moderation_reason="spam",
        )

        same_timestamp = base_time + timedelta(minutes=5)
        Comment.objects.filter(pk=later_id_earlier_time.pk).update(created_at=base_time)
        Comment.objects.filter(pk__in=[same_time_first.pk, same_time_second.pk]).update(
            created_at=same_timestamp
        )

        expected_ids = [
            later_id_earlier_time.pk,
            same_time_first.pk,
            same_time_second.pk,
        ]

        ids_response = self.client.get(f"/api/comment/post/{self.post.pk}/ids")
        self.assertEqual(ids_response.status_code, 200)
        self.assertEqual(ids_response.json()["ids"], expected_ids)

        for path in (
            f"/api/comment/post/{self.post.pk}",
            f"/api/comment/post/{self.post.pk}/all",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                comments = response.json()["comments"]
                self.assertEqual([item["id"] for item in comments], expected_ids)

                oauth_item, named_anon, blank_anon = comments
                self.assertNotIn("guest_id", oauth_item)
                self.assertFalse(oauth_item["is_anonymous"])
                self.assertIsInstance(oauth_item["author_key"], str)
                self.assertEqual(len(oauth_item["author_key"]), 16)
                self.assertEqual(oauth_item["guest_name"], self.guest.name)
                self.assertEqual(oauth_item["avatar"], self.avatar.url)

                self.assertNotIn("guest_id", named_anon)
                self.assertTrue(named_anon["is_anonymous"])
                self.assertIsNone(named_anon["author_key"])
                self.assertEqual(named_anon["guest_name"], "Visitor")
                self.assertEqual(named_anon["avatar"], "")

                self.assertNotIn("guest_id", blank_anon)
                self.assertTrue(blank_anon["is_anonymous"])
                self.assertIsNone(blank_anon["author_key"])
                self.assertEqual(blank_anon["guest_name"], "")
                self.assertEqual(blank_anon["avatar"], "")

        detail_published = self.client.get(f"/api/comment/{same_time_second.pk}")
        self.assertEqual(detail_published.status_code, 200)
        self.assertNotIn("guest_id", detail_published.json())
        self.assertEqual(detail_published.json()["guest_name"], "")
        self.assertEqual(detail_published.json()["avatar"], "")
        self.assertIsNone(detail_published.json()["author_key"])
        self.assertTrue(detail_published.json()["is_anonymous"])

        self.assertEqual(
            self.client.get(f"/api/comment/{pending_comment.pk}").status_code, 404
        )
        self.assertEqual(
            self.client.get(f"/api/comment/{spam_comment.pk}").status_code, 404
        )

    def test_author_key_is_stable_within_post_and_scoped_per_post(self):
        other_post = Post.objects.create(
            title="other post", content="other", slug="other_post"
        )
        other_guest = Guest.objects.create(
            name="other-user", email="other-user@example.com"
        )
        c1 = Comment.objects.create(content="c1", post=self.post, guest=self.guest)
        c2 = Comment.objects.create(content="c2", post=self.post, guest=self.guest)
        c_other_guest = Comment.objects.create(
            content="c3", post=self.post, guest=other_guest
        )
        c_other_post = Comment.objects.create(
            content="c4", post=other_post, guest=self.guest
        )

        key1 = self.client.get(f"/api/comment/{c1.pk}").json()["author_key"]
        key2 = self.client.get(f"/api/comment/{c2.pk}").json()["author_key"]
        key_other_guest = self.client.get(f"/api/comment/{c_other_guest.pk}").json()[
            "author_key"
        ]
        key_other_post = self.client.get(f"/api/comment/{c_other_post.pk}").json()[
            "author_key"
        ]

        self.assertEqual(key1, key2)
        self.assertNotEqual(key1, key_other_guest)
        self.assertNotEqual(key1, key_other_post)


@override_settings(SECURE_SSL_REDIRECT=False)
class CommentAnonymousMigrationTest(TransactionTestCase):
    def test_existing_comments_default_to_published_and_legacy_and_remain_readable(
        self,
    ):
        executor = MigrationExecutor(connection)
        before = [
            ("api", "0061_captcha"),
            (
                "media_service",
                "0004_alter_uploader_ids",
            ),
        ]
        with connection.cursor() as cursor:
            cursor.execute("CREATE SCHEMA comment_anon_migration_test")
            cursor.execute("SET search_path TO comment_anon_migration_test, public")
        self.addCleanup(self.cleanup_schema)

        state = executor.loader.project_state(before)
        apps = state.apps
        with connection.schema_editor() as editor:
            for model in apps.get_models():
                editor.create_model(model)

        guest = apps.get_model("api", "Guest").objects.create(
            name="Legacy Guest",
            email="legacy@example.com",
        )
        post = apps.get_model("api", "Post").objects.create(
            title="Legacy post",
            slug="legacy-post",
            content="test",
            content_update_at=timezone.now(),
        )
        old_comment = apps.get_model("api", "Comment").objects.create(
            guest=guest,
            post=post,
            content="legacy comment body",
        )
        apps.get_model("api", "Captcha").objects.create(mode="pow")

        with connection.schema_editor() as editor:
            state = executor.loader.get_migration(
                "api", "0062_comment_anonymous_moderation"
            ).apply(state, editor)

        apps = state.apps
        migrated_comment = apps.get_model("api", "Comment").objects.get(
            pk=old_comment.pk
        )
        self.assertEqual(migrated_comment.status, "published")
        self.assertEqual(migrated_comment.content_html, "")
        self.assertEqual(migrated_comment.render_version, 0)
        self.assertEqual(migrated_comment.author_name, "")
        self.assertEqual(migrated_comment.moderation_reason, "")
        self.assertEqual(migrated_comment.ip_hash, "")
        self.assertEqual(migrated_comment.guest_id, guest.pk)

        migrated_captcha = apps.get_model("api", "Captcha").objects.get(pk=1)
        self.assertTrue(migrated_captcha.allow_anonymous)
        self.assertEqual(migrated_captcha.anonymous_mode, "pow")
        self.assertFalse(migrated_captcha.anonymous_require_review)

        response = self.client.get(f"/api/comment/{old_comment.pk}")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["content"], "legacy comment body")
        self.assertEqual(payload["guest_name"], "Legacy Guest")
        self.assertFalse(payload["is_anonymous"])

    def cleanup_schema(self):
        with connection.cursor() as cursor:
            cursor.execute("SET search_path TO public")
            cursor.execute("DROP SCHEMA IF EXISTS comment_anon_migration_test CASCADE")
