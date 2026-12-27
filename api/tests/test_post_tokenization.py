from importlib import import_module
from unittest.mock import patch

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase
from jieba_rs_py import tokenize_document

from api.models import Post
from api.post_search import perform_full_text_search, post_search
from api.utils import extract_metadata


class PostTokenizationTests(TestCase):
    def test_index_and_query_normalize_delimiters(self):
        content = "数据库搜索引擎 Markdown-it-rs 2026-12-25"
        post = Post.objects.create(
            title="Published", content=content, status="published"
        )
        Post.objects.create(title="Unpublished article", content=content)
        for term in ("搜索", "引擎", "Markdown-it", "Markdown it", "2026"):
            with self.subTest(term=term):
                hits = perform_full_text_search(term)
                self.assertEqual([hit["id"] for hit in hits], [post.pk])

    def test_metadata_preserves_manual_keywords(self):
        text = "---\nkeywords: [Rust]\ntags: [Python]\n---\n数据库 数据库"
        with patch("api.utils.extract_keywords") as extract:
            self.assertEqual(extract_metadata(text, 2)["keywords"], "Rust,Python")
            extract.assert_not_called()
        self.assertEqual(extract_metadata(text, 3)["keywords"], "Rust,Python,数据库")

    def test_migration_updates_only_search_fields_including_drafts(self):
        published = Post.objects.create(
            title="Published", content="Markdown-it-rs", status="published"
        )
        draft = Post.objects.create(title="Unpublished article", content="搜索引擎")
        Post.objects.filter(pk=published.pk).update(tokenized_content="old")
        Post.objects.filter(pk=draft.pk).update(tokenized_content=None)
        migration = import_module("api.migrations.0065_retokenize_posts")
        apps = (
            MigrationExecutor(connection)
            .loader.project_state([("api", "0065_retokenize_posts")])
            .apps
        )
        with (
            connection.schema_editor() as editor,
            self.captureOnCommitCallbacks() as callbacks,
            patch.object(Post, "save") as save,
        ):
            migration.retokenize_posts(apps, editor)
        save.assert_not_called()
        self.assertEqual(callbacks, [])
        for post in (published, draft):
            stored = Post.objects.get(pk=post.pk)
            self.assertEqual(stored.tokenized_content, tokenize_document(post.content))
            for name in ("title", "keywords", "meta_description"):
                self.assertEqual(
                    getattr(stored, f"tokenized_{name}"),
                    tokenize_document(getattr(post, name)),
                )
            self.assertEqual(stored.content_html, post.content_html)
            self.assertEqual(stored.updated_at, post.updated_at)
            self.assertEqual(stored.content_update_at, post.content_update_at)
        self.assertEqual(perform_full_text_search("Markdown-it")[0]["id"], published.pk)

    def test_compounds_and_technical_terms(self):
        cases = [
            ("软件开发", "软件开发工具", "软件和开发"),
            ("版本控制", "版本控制系统", "版本更新和权限控制"),
            ("编辑器", "文本编辑器", "编辑文章"),
            ("市长", "南京市长发表讲话", "市区长街"),
            ("python.org", "https://docs.python.org/", "python 和 org"),
            ("example.com", "www.example.com", "example com"),
            ("C++", "C++17 教程", "C 语言"),
            ("C#", "C# 开发", "C 语言"),
            ("Go", "Go 教程", "Django 教程"),
            ("3.14", "Python 3.14", "Python 3.140"),
            ("nodejs", "Node.js 项目", "Node 图"),
            ("dotnet", ".NET 应用", "网络"),
        ]
        expected = {}
        for index, (query, content, distractor) in enumerate(cases):
            expected[query] = Post.objects.create(
                title=f"Article {index}", content=content, status="published"
            ).pk
            Post.objects.create(
                title=f"Other {index}", content=distractor, status="published"
            )
        for query, pk in expected.items():
            with self.subTest(query=query):
                self.assertEqual(
                    [item["id"] for item in perform_full_text_search(query)], [pk]
                )

    def test_title_priority_survives_fusion_and_fallback(self):
        body = Post.objects.create(
            title="Body", content="代码块 " * 50, status="published"
        )
        partial = Post.objects.create(
            title="代码块折叠", content="Other", status="published"
        )
        exact = Post.objects.create(title="代码块", content="Other", status="published")
        with patch("api.post_search.perform_semantic_search") as semantic:
            for hits in (None, [], [{"id": body.pk, "score": 0.1}]):
                semantic.return_value = hits
                self.assertEqual(
                    [row["id"] for row in post_search("代码块")],
                    [exact.pk, partial.pk, body.pk],
                )

    def test_metadata_and_live_tags(self):
        post = Post.objects.create(title="Title", content="Other", status="published")
        post.keywords = "软件开发工具"
        post.meta_description = "文本编辑器"
        post.save(update_fields=["keywords", "meta_description"])
        post.tags.create(name="Rust")
        for term in ("软件开发", "编辑器", "rust"):
            self.assertEqual(perform_full_text_search(term)[0]["id"], post.pk)
        post.tags.clear()
        self.assertEqual(perform_full_text_search("rust"), [])

    def test_title_only_save(self):
        post = Post.objects.create(title="First", content="Other", status="published")
        post.title = "代码块折叠"
        with patch("api.tasks.generate_post_chunks_embedding_task.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                post.save(update_fields=["title"])
            delay.assert_called_once_with(post.pk)
        self.assertEqual(perform_full_text_search("折叠")[0]["id"], post.pk)
        self.assertEqual(perform_full_text_search("First"), [])

    def test_explicit_metadata_survives_body_changes_even_when_identical(self):
        post = Post.objects.create(
            title="Article", content="First", keywords="First", meta_description="First"
        )
        post.content = "Second"
        post.save(update_fields=["content"])
        post.refresh_from_db()
        self.assertEqual(post.keywords, "First")
        self.assertEqual(post.meta_description, "First")

    def test_bulk_title_update(self):
        post = Post.objects.create(title="First", content="Other", status="published")
        post.title = "软件开发工具"
        with patch("api.tasks.generate_post_chunks_embedding_task.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                Post.objects.bulk_update([post], ["title"])
            delay.assert_called_once_with(post.pk)
        self.assertEqual(perform_full_text_search("软件开发")[0]["id"], post.pk)

    def test_technical_query_prefers_lexical_and_question_prefers_semantic(self):
        first = Post.objects.create(
            title="One", content="Rust 如何搜索", status="published"
        )
        second = Post.objects.create(title="Two", content="Other", status="published")
        with patch(
            "api.post_search.perform_semantic_search",
            return_value=[{"id": second.pk, "score": 0.1}],
        ):
            self.assertEqual(post_search("Rust")[0]["id"], first.pk)
            self.assertEqual(post_search("如何搜索")[0]["id"], second.pk)
            self.assertEqual(post_search("  "), [])
