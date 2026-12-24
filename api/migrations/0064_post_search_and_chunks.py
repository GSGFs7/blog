import logging

from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.db import migrations, models, transaction

logger = logging.getLogger(__name__)


def enqueue_repairs(post_ids):
    from api.tasks import generate_post_chunks_embedding_task

    for post_id in post_ids:
        try:
            generate_post_chunks_embedding_task.delay(post_id)
        except Exception:
            logger.exception(
                "文章 %s 的向量修复任务提交失败，请在后台重新生成向量", post_id
            )


def repair_post_chunks(apps, schema_editor):
    from api.text_chunking import chunk_text

    alias = schema_editor.connection.alias
    posts = apps.get_model("api", "Post").objects.using(alias)
    chunks = apps.get_model("api", "PostChunk").objects.using(alias)
    candidates = (
        posts.filter(pk__in=chunks.values("post_id"))
        .only("content")
        .order_by("pk")
        .prefetch_related(
            models.Prefetch(
                "chunks",
                queryset=chunks.only("post_id", "chunk_index", "content").order_by(
                    "chunk_index"
                ),
            )
        )
    )
    post_ids = []
    for post in candidates.iterator(chunk_size=100):
        actual = [(chunk.chunk_index, chunk.content) for chunk in post.chunks.all()]
        if actual != list(enumerate(chunk_text(post.content))):
            post_ids.append(post.pk)
    if post_ids:
        transaction.on_commit(lambda: enqueue_repairs(post_ids), using=alias)


def restore_search_vectors(apps, schema_editor):
    Post = apps.get_model("api", "Post")
    Post.objects.using(schema_editor.connection.alias).update(
        pg_gin_search_vector=SearchVector("title", "tokenized_content", config="simple")
    )


class Migration(migrations.Migration):
    replaces = [
        ("api", "0064_unique_post_chunk_index"),
        ("api", "0065_repair_post_chunks"),
        ("api", "0066_generated_post_search_vector"),
    ]
    dependencies = [
        ("api", "0063_comment_reply_to_comment_root_alter_comment_guest_and_more"),
    ]

    operations = [
        migrations.RunSQL(
            """
            DELETE FROM api_postchunk WHERE id IN (
                SELECT id FROM (
                    SELECT id, ROW_NUMBER() OVER (
                        PARTITION BY post_id, chunk_index
                        ORDER BY created_at DESC, id DESC
                    ) AS position
                    FROM api_postchunk
                ) ranked WHERE position > 1
            )
            """,
            reverse_sql=migrations.RunSQL.noop,
        ),
        migrations.AddConstraint(
            model_name="postchunk",
            constraint=models.UniqueConstraint(
                fields=("post", "chunk_index"), name="unique_post_chunk_index"
            ),
        ),
        migrations.RunPython(repair_post_chunks, migrations.RunPython.noop),
        migrations.RemoveIndex(model_name="post", name="api_post_pg_gin__ce08df_gin"),
        migrations.RunPython(migrations.RunPython.noop, restore_search_vectors),
        migrations.RemoveField(model_name="post", name="pg_gin_search_vector"),
        migrations.AddField(
            model_name="post",
            name="pg_gin_search_vector",
            field=models.GeneratedField(
                db_persist=True,
                expression=SearchVector("title", "tokenized_content", config="simple"),
                output_field=SearchVectorField(),
            ),
        ),
        migrations.AddIndex(
            model_name="post",
            index=GinIndex(
                fields=["pg_gin_search_vector"], name="api_post_pg_gin__ce08df_gin"
            ),
        ),
    ]
