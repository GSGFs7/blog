import json
from datetime import timedelta
from unittest.mock import patch

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.models import RestrictedError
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
from api.routers.comment import _ERROR_STATUS
from api.services.comment import CommentErrorCode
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

    def test_client_reply_preserves_content_and_uses_message_errors(self):
        root = Comment.objects.create(post=self.post, content="root")
        target = Comment.objects.create(
            post=self.post, content="target", root=root, reply_to=root
        )
        data = {
            "provider_key": "myself",
            "user_id": "114514",
            "content": "  reply  ",
            "post_id": self.post.pk,
            "reply_to_id": target.pk,
        }

        def submit():
            token = create_client_token(
                self.api_client.client_id, self.credential.kid, self.credential.secret
            )
            return self.client.post(
                "/api/comment/new",
                data,
                content_type="application/json",
                headers={"Authorization": f"Bearer {token}"},
            )

        response = submit()
        self.assertEqual(response.status_code, 200)
        reply = Comment.objects.get(pk=response.json()["id"])
        self.assertEqual(reply.content, data["content"])
        self.assertEqual(reply.root_id, root.pk)
        self.assertEqual(reply.reply_to_id, target.pk)

        Comment.objects.filter(pk=target.pk).update(status=Comment.Status.SPAM)
        response = submit()
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"message": "Reply target not found"})
        self.assertEqual(Comment.objects.count(), 3)

    def test_comment_error_status_mapping_is_exhaustive(self):
        self.assertEqual(set(_ERROR_STATUS), set(CommentErrorCode))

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

    def test_replies_flatten_to_two_levels_and_hide_unpublished_roots_or_targets(self):
        other_guest = Guest.objects.create(
            name="reply-user", email="reply-user@example.com"
        )
        root = Comment.objects.create(content="root", post=self.post, guest=self.guest)
        first_reply = Comment.objects.create(
            content="first reply",
            post=self.post,
            guest=other_guest,
            root=root,
            reply_to=root,
        )
        nested_reply = Comment.objects.create(
            content="reply to reply",
            post=self.post,
            guest=self.guest,
            root=root,
            reply_to=first_reply,
        )

        with self.assertNumQueries(2) as queries:
            response = self.client.get(f"/api/comment/post/{self.post.pk}/all")
        self.assertEqual(response.status_code, 200)
        items = {item["id"]: item for item in response.json()["comments"]}

        with self.assertNumQueries(1) as detail_queries:
            detail = self.client.get(f"/api/comment/{nested_reply.pk}")
        self.assertEqual(detail.json(), items[nested_reply.pk])
        for query in (queries[-1], detail_queries[0]):
            self.assertIn('"content_html"', query["sql"])
            self.assertIn('"render_version"', query["sql"])
            self.assertEqual(query["sql"].count('"content"'), 1)

        self.assertIsNone(items[root.pk]["root_id"])
        self.assertIsNone(items[root.pk]["reply_to_id"])
        self.assertIsNone(items[root.pk]["reply_to_name"])

        self.assertEqual(items[first_reply.pk]["root_id"], root.pk)
        self.assertEqual(items[first_reply.pk]["reply_to_id"], root.pk)
        self.assertEqual(items[first_reply.pk]["reply_to_name"], self.guest.name)

        self.assertEqual(items[nested_reply.pk]["root_id"], root.pk)
        self.assertEqual(items[nested_reply.pk]["reply_to_id"], first_reply.pk)
        self.assertEqual(items[nested_reply.pk]["reply_to_name"], other_guest.name)

        Comment.objects.filter(pk=first_reply.pk).update(status=Comment.Status.SPAM)
        response = self.client.get(f"/api/comment/post/{self.post.pk}/all")
        items = {item["id"]: item for item in response.json()["comments"]}
        self.assertNotIn(first_reply.pk, items)
        self.assertIn(nested_reply.pk, items)
        self.assertIsNone(items[nested_reply.pk]["reply_to_id"])
        self.assertIsNone(items[nested_reply.pk]["reply_to_name"])

        Comment.objects.filter(pk=root.pk).update(status=Comment.Status.PENDING)
        response = self.client.get(f"/api/comment/post/{self.post.pk}/all")
        self.assertEqual(response.json()["comments"], [])
        self.assertEqual(
            self.client.get(f"/api/comment/{nested_reply.pk}").status_code, 404
        )
        self.assertEqual(
            self.client.get(f"/api/comment/post/{self.post.pk}/ids").json()["ids"], []
        )

    def test_reply_to_unnamed_anonymous_sub_reply_preserves_target_id(self):
        root = Comment.objects.create(content="root", post=self.post, guest=self.guest)
        anon_reply = Comment.objects.create(
            content="anon reply",
            post=self.post,
            guest=None,
            author_name="",
            root=root,
            reply_to=root,
        )
        reply_to_anon = Comment.objects.create(
            content="reply to anon",
            post=self.post,
            guest=self.guest,
            root=root,
            reply_to=anon_reply,
        )

        response = self.client.get(f"/api/comment/{reply_to_anon.pk}")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["root_id"], root.pk)
        self.assertEqual(payload["reply_to_id"], anon_reply.pk)
        self.assertIsNone(payload["reply_to_name"])

    def test_root_delete_is_restricted_while_post_cascade_and_guest_set_null_work(self):
        other_guest = Guest.objects.create(
            name="reply-user", email="reply-user@example.com"
        )
        root = Comment.objects.create(content="root", post=self.post, guest=self.guest)
        reply = Comment.objects.create(
            content="reply",
            post=self.post,
            guest=other_guest,
            root=root,
            reply_to=root,
        )

        with self.assertRaises(RestrictedError):
            root.delete()

        self.guest.delete()
        root.refresh_from_db()
        reply.refresh_from_db()
        self.assertIsNone(root.guest_id)
        self.assertEqual(reply.root_id, root.pk)
        self.assertEqual(reply.guest_id, other_guest.pk)

        reply.delete()
        root.delete()
        self.assertFalse(Comment.objects.filter(pk__in=[root.pk, reply.pk]).exists())

        another_post = Post.objects.create(
            title="cascade post", content="body", slug="cascade-post"
        )
        post_root = Comment.objects.create(
            content="post root", post=another_post, guest=other_guest
        )
        post_reply = Comment.objects.create(
            content="post reply",
            post=another_post,
            guest=other_guest,
            root=post_root,
            reply_to=post_root,
        )
        another_post.delete()
        self.assertFalse(
            Comment.objects.filter(pk__in=[post_root.pk, post_reply.pk]).exists()
        )

    def test_deleted_root_renders_redacted_tombstone_only_while_replies_exist(self):
        other_guest = Guest.objects.create(
            name="reply-user", email="reply-user@example.com"
        )
        root = Comment.objects.create(
            content="secret root body", post=self.post, guest=self.guest
        )
        first_reply = Comment.objects.create(
            content="first reply",
            post=self.post,
            guest=other_guest,
            root=root,
            reply_to=root,
        )
        nested_reply = Comment.objects.create(
            content="nested reply",
            post=self.post,
            guest=self.guest,
            root=root,
            reply_to=first_reply,
        )

        Comment.objects.filter(pk=root.pk).update(status=Comment.Status.DELETED)

        with self.assertNumQueries(2):
            response = self.client.get(f"/api/comment/post/{self.post.pk}/all")
        self.assertEqual(response.status_code, 200)
        items = {item["id"]: item for item in response.json()["comments"]}
        self.assertEqual(set(items), {root.pk, first_reply.pk, nested_reply.pk})

        tombstone = items[root.pk]
        self.assertTrue(tombstone["is_deleted"])
        self.assertEqual(tombstone["content"], "")
        self.assertEqual(tombstone["guest_name"], "")
        self.assertEqual(tombstone["avatar"], "")
        self.assertIsNone(tombstone["author_key"])
        self.assertTrue(tombstone["is_anonymous"])

        self.assertFalse(items[first_reply.pk]["is_deleted"])
        self.assertEqual(items[first_reply.pk]["root_id"], root.pk)
        self.assertIsNone(items[first_reply.pk]["reply_to_id"])
        self.assertIsNone(items[first_reply.pk]["reply_to_name"])

        self.assertEqual(items[nested_reply.pk]["root_id"], root.pk)
        self.assertEqual(items[nested_reply.pk]["reply_to_id"], first_reply.pk)
        self.assertEqual(items[nested_reply.pk]["reply_to_name"], other_guest.name)

        self.assertEqual(
            self.client.get(f"/api/comment/post/{self.post.pk}/ids").json()["ids"],
            [root.pk, first_reply.pk, nested_reply.pk],
        )
        detail = self.client.get(f"/api/comment/{root.pk}")
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(detail.json()["is_deleted"])
        self.assertEqual(detail.json()["content"], "")

        def auth_headers():
            token = create_client_token(
                self.api_client.client_id, self.credential.kid, self.credential.secret
            )
            return {"Authorization": f"Bearer {token}"}

        reply_to_deleted_root = self.client.post(
            "/api/comment/new",
            data=json.dumps(
                {
                    "provider_key": "myself",
                    "user_id": "114514",
                    "content": "reply to tombstone",
                    "post_id": self.post.pk,
                    "reply_to_id": root.pk,
                }
            ),
            headers=auth_headers(),
            content_type="application/json",
        )
        self.assertEqual(reply_to_deleted_root.status_code, 200)
        tombstone_reply = Comment.objects.get(pk=reply_to_deleted_root.json()["id"])
        self.assertEqual(tombstone_reply.root_id, root.pk)
        self.assertEqual(tombstone_reply.reply_to_id, root.pk)

        reply_under_tombstone = self.client.post(
            "/api/comment/new",
            data=json.dumps(
                {
                    "provider_key": "myself",
                    "user_id": "114514",
                    "content": "reply to live reply",
                    "post_id": self.post.pk,
                    "reply_to_id": first_reply.pk,
                }
            ),
            headers=auth_headers(),
            content_type="application/json",
        )
        self.assertEqual(reply_under_tombstone.status_code, 200)
        created_reply = Comment.objects.get(pk=reply_under_tombstone.json()["id"])
        self.assertEqual(created_reply.root_id, root.pk)
        self.assertEqual(created_reply.reply_to_id, first_reply.pk)

        Comment.objects.filter(
            pk__in=[
                first_reply.pk,
                nested_reply.pk,
                tombstone_reply.pk,
                created_reply.pk,
            ]
        ).update(status=Comment.Status.DELETED)

        self.assertEqual(
            self.client.get(f"/api/comment/post/{self.post.pk}/all").json()["comments"],
            [],
        )
        self.assertEqual(
            self.client.get(f"/api/comment/post/{self.post.pk}/ids").json()["ids"], []
        )
        self.assertEqual(self.client.get(f"/api/comment/{root.pk}").status_code, 404)
        reply_to_hidden_deleted_root = self.client.post(
            "/api/comment/new",
            data=json.dumps(
                {
                    "provider_key": "myself",
                    "user_id": "114514",
                    "content": "cannot reply to hidden tombstone",
                    "post_id": self.post.pk,
                    "reply_to_id": root.pk,
                }
            ),
            headers=auth_headers(),
            content_type="application/json",
        )
        self.assertEqual(reply_to_hidden_deleted_root.status_code, 404)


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

        with connection.schema_editor() as editor:
            state = executor.loader.get_migration(
                "api", "0063_comment_reply_to_comment_root_alter_comment_guest_and_more"
            ).apply(state, editor)

        response = self.client.get(f"/api/comment/{old_comment.pk}")
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["content"], "legacy comment body")
        self.assertEqual(payload["guest_name"], "Legacy Guest")
        self.assertFalse(payload["is_anonymous"])
        self.assertIsNone(payload["root_id"])
        self.assertIsNone(payload["reply_to_id"])
        self.assertIsNone(payload["reply_to_name"])

    def cleanup_schema(self):
        with connection.cursor() as cursor:
            cursor.execute("SET search_path TO public")
            cursor.execute("DROP SCHEMA IF EXISTS comment_anon_migration_test CASCADE")
