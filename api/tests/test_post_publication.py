from importlib import import_module
from unittest.mock import patch

from django.contrib.postgres.search import SearchQuery
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext

from api.markdown import Markdown
from api.models import Post, PostChunk
from api.tasks import generate_post_chunks_embedding_task as generate
from api.tasks import regenerate_post_content_task, rerender_post_markdown_task


class PostPublicationTests(TestCase):
    def setUp(self):
        self.post = Post.objects.create(title="Article", content="# Original")

    def test_search_vector_is_written_in_the_same_statement(self):
        post = Post(title="Alpha", content="First")
        with CaptureQueriesContext(connection) as queries:
            post.save()
            post.title = "Beta"
            post.save(update_fields=["title"])
            post.content = "Second"
            post.save(update_fields=["content"])
        writes = [
            query["sql"].split()[0]
            for query in queries
            if query["sql"].startswith(
                ('INSERT INTO "api_post" ', 'UPDATE "api_post" ')
            )
        ]
        self.assertEqual(writes, ["INSERT", "UPDATE", "UPDATE"])
        posts = Post.objects.filter(pk=post.pk)
        self.assertTrue(
            posts.filter(
                pg_gin_search_vector=SearchQuery("beta second", config="simple")
            ).exists()
        )
        self.assertFalse(
            posts.filter(
                pg_gin_search_vector=SearchQuery(
                    "alpha | first", config="simple", search_type="raw"
                )
            ).exists()
        )

    def test_queryset_update_refreshes_search_vector(self):
        posts = Post.objects.filter(pk=self.post.pk)
        posts.update(title="Renamed")
        self.assertTrue(
            posts.filter(
                pg_gin_search_vector=SearchQuery("renamed original", config="simple")
            ).exists()
        )

    def test_render_failure_preserves_previous_version(self):
        original = Post.objects.values().get(pk=self.post.pk)
        self.post.content = "# Changed"
        with (
            self.captureOnCommitCallbacks() as callbacks,
            patch.object(Markdown, "render_with_toc", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            self.post.save()
        self.assertEqual(Post.objects.values().get(pk=self.post.pk), original)
        self.assertEqual(callbacks, [])

    def test_partial_content_save_refreshes_derived_fields_after_commit(self):
        original_time = self.post.content_update_at
        self.post.content = "# Changed"
        with patch.object(generate, "delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                self.post.save(update_fields=["content"])
                delay.assert_not_called()
            delay.assert_called_once_with(self.post.pk)
        self.post.refresh_from_db()
        self.assertGreater(self.post.content_update_at, original_time)
        self.assertIn("Changed", self.post.tokenized_content)
        self.assertEqual(
            (self.post.content_html, self.post.toc),
            Markdown().render_with_toc(self.post.content),
        )

    def test_title_changes_refresh_only_embeddings(self):
        original_time = self.post.content_update_at
        with (
            self.captureOnCommitCallbacks() as callbacks,
            patch.object(Markdown, "render_with_toc") as render,
        ):
            self.post.title = "Renamed"
            self.post.save()
            self.post.content = "Unsaved"
            self.post.save(update_fields=["order"])
        render.assert_not_called()
        self.assertEqual(len(callbacks), 1)
        self.post.refresh_from_db()
        self.assertEqual(self.post.content, "# Original")
        self.assertIn("Original", self.post.content_html)
        self.assertEqual(self.post.content_update_at, original_time)

    def test_missing_derived_fields_are_repaired_without_changing_content(self):
        original_time = self.post.content_update_at
        for field in ("content_html", "toc", "tokenized_content"):
            with (
                self.subTest(field=field),
                self.captureOnCommitCallbacks() as callbacks,
            ):
                Post.objects.filter(pk=self.post.pk).update(**{field: None})
                self.post.save()
                self.post.refresh_from_db()
                self.assertEqual(self.post.content_update_at, original_time)
                self.assertEqual(
                    (self.post.content_html, self.post.toc),
                    Markdown().render_with_toc(self.post.content),
                )
                self.assertIn("Original", self.post.tokenized_content)
            self.assertEqual(callbacks, [])

    def test_markdown_only_updates_html_and_toc_without_tokenization(self):
        posts = Post.objects.filter(pk=self.post.pk)
        posts.update(content_html="old", toc=[], tokenized_content="keep")
        expected = posts.values().get()
        expected["content_html"], expected["toc"] = Markdown().render_with_toc(
            self.post.content
        )
        with (
            patch("api.services.post_content.tokenize_document") as tokenize,
            patch.object(Post, "save") as save,
            self.captureOnCommitCallbacks() as callbacks,
            self.assertNumQueries(2) as queries,
        ):
            rerender_post_markdown_task(self.post.pk)
        self.assertNotIn("FOR UPDATE", queries[0]["sql"])
        self.assertNotIn("content_html", queries[0]["sql"])
        self.assertNotIn("tokenized_content", queries[1]["sql"])
        tokenize.assert_not_called()
        save.assert_not_called()
        self.assertEqual(callbacks, [])
        self.assertEqual(posts.values().get(), expected)

    def test_regeneration_uses_latest_content_and_queues_embeddings_after_commit(self):
        self.post.content = "# Edited"
        self.post.save()
        original_time = self.post.content_update_at
        Post.objects.filter(pk=self.post.pk).update(
            content_html="stale", toc=[], tokenized_content="stale"
        )
        with patch.object(generate, "delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                with self.assertNumQueries(2):
                    regenerate_post_content_task(self.post.pk)
                delay.assert_not_called()
            delay.assert_called_once_with(self.post.pk)
        self.post.refresh_from_db()
        self.assertEqual(self.post.content_update_at, original_time)
        self.assertEqual(
            (self.post.content_html, self.post.toc),
            Markdown().render_with_toc("# Edited"),
        )
        self.assertIn("Edited", self.post.tokenized_content)

    def test_regeneration_failure_preserves_previous_content(self):
        original = Post.objects.values().get(pk=self.post.pk)
        with (
            self.captureOnCommitCallbacks() as callbacks,
            patch.object(Markdown, "render_with_toc", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            regenerate_post_content_task(self.post.pk)
        self.assertEqual(Post.objects.values().get(pk=self.post.pk), original)
        self.assertEqual(callbacks, [])

    def test_regeneration_skips_deleted_post(self):
        post_id = self.post.pk
        self.post.delete()
        with (
            patch.object(Post, "save") as save,
            self.captureOnCommitCallbacks() as callbacks,
        ):
            regenerate_post_content_task(post_id)
        save.assert_not_called()
        self.assertEqual(callbacks, [])

    def test_explicit_regeneration_preserves_content_timestamp(self):
        original_time = self.post.content_update_at
        with (
            patch.object(generate, "delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
            patch.object(Markdown, "render_with_toc", return_value=("rebuilt", [])),
        ):
            self.post.save(regenerate=True)
        delay.assert_called_once_with(self.post.pk)
        self.post.refresh_from_db()
        self.assertEqual(self.post.content_html, "rebuilt")
        self.assertEqual(self.post.content_update_at, original_time)


class PostRegenerationRaceTests(TransactionTestCase):
    def test_concurrent_edit_wins_during_rendering(self):
        for task in (regenerate_post_content_task, rerender_post_markdown_task):
            with self.subTest(task=task.name), patch.object(generate, "delay") as delay:
                post = Post.objects.create(title=task.__name__, content="# Original")
                delay.reset_mock()

                def edit_during_render(content):
                    self.assertFalse(connection.in_atomic_block)
                    Post.objects.filter(pk=post.pk).update(
                        content="# New",
                        content_html="new",
                        toc=[],
                        tokenized_content="new",
                    )
                    return "stale", [{"title": "old"}]

                with patch.object(
                    Markdown, "render_with_toc", side_effect=edit_during_render
                ):
                    task(post.pk)
                post.refresh_from_db()
                self.assertEqual(post.content, "# New")
                self.assertEqual(post.content_html, "new")
                self.assertEqual(post.toc, [])
                self.assertEqual(post.tokenized_content, "new")
                delay.assert_not_called()


class PostEmbeddingTests(TransactionTestCase):
    def setUp(self):
        self.enterContext(patch.object(generate, "delay"))
        self.model = self.enterContext(patch("api.tasks.get_ml_model")).return_value
        self.vector = [0.1] * 768
        self.post = Post.objects.create(title="Article", content="Original")
        self.chunk = self.post.chunks.create(
            content="Previous", embedding=self.vector, chunk_index=0
        )

    def test_stale_task_cannot_replace_newer_chunks(self):
        def edit_during_inference(texts, *, title):
            self.assertFalse(connection.in_atomic_block)
            self.assertTrue(self.post.chunks.filter(pk=self.chunk.pk).exists())
            self.post.content = "Changed"
            self.post.save()
            self.model.embed_documents.side_effect = None
            self.model.embed_documents.return_value = [self.vector]
            generate(self.post.pk)
            return [self.vector]

        self.model.embed_documents.side_effect = edit_during_inference
        generate(self.post.pk)
        self.assertEqual(self.post.chunks.get().content, "Changed")

    def test_title_change_during_inference_preserves_previous_chunks(self):
        def rename(texts, *, title):
            self.assertEqual(title, "Article")
            self.post.title = "Renamed"
            self.post.save(update_fields=["title"])
            return [self.vector]

        self.model.embed_documents.side_effect = rename
        generate(self.post.pk)
        self.assertEqual(self.post.chunks.get(), self.chunk)

    def test_failed_replacement_rolls_back_deletion(self):
        self.model.embed_documents.return_value = [self.vector]
        with (
            patch.object(PostChunk.objects, "bulk_create", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            generate(self.post.pk)
        self.assertEqual(self.post.chunks.get(), self.chunk)

    def test_empty_text_clears_chunks_without_inference(self):
        self.post.content = " "
        self.post.save()
        generate(self.post.pk)
        self.model.embed_documents.assert_not_called()
        self.assertFalse(self.post.chunks.exists())

    def test_duplicate_index_rejected(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.post.chunks.create(
                content="duplicate", embedding=self.vector, chunk_index=0
            )


class PostChunkRepairTests(TestCase):
    def test_mixed_versions_are_rebuilt_after_commit(self):
        post = Post.objects.create(title="Shortened", content="New")
        other = Post.objects.create(title="Unchanged", content="Valid")
        vector = [0.1] * 768
        post.chunks.create(content="New", embedding=vector, chunk_index=0)
        post.chunks.create(content="Old tail", embedding=vector, chunk_index=1)
        valid = other.chunks.create(content="Valid", embedding=vector, chunk_index=0)
        loader = MigrationExecutor(connection).loader
        migration = import_module("api.migrations.0064_post_search_and_chunks")
        state = loader.project_state([("api", "0064_post_search_and_chunks")])

        with (
            patch("api.tasks.get_ml_model") as model,
            patch.object(generate, "delay", side_effect=generate.run) as delay,
        ):
            model.return_value.embed_documents.return_value = [vector]
            with self.captureOnCommitCallbacks(execute=True):
                with connection.schema_editor() as editor:
                    migration.repair_post_chunks(state.apps, editor)
                delay.assert_not_called()
                self.assertEqual(post.chunks.count(), 2)
            delay.assert_called_once_with(post.pk)
            self.assertEqual(post.chunks.get().content, "New")
            self.assertEqual(other.chunks.get(), valid)
