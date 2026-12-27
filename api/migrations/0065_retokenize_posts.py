from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.db import migrations, models


def retokenize_posts(apps, schema_editor):
    from jieba_rs_py import tokenize_document

    posts = apps.get_model("api", "Post").objects.using(schema_editor.connection.alias)
    fields = ("title", "keywords", "meta_description", "content")
    rows = posts.order_by("pk").values("pk", *fields)
    for row in rows.iterator(chunk_size=50):
        posts.filter(pk=row["pk"]).update(
            **{f"tokenized_{name}": tokenize_document(row[name]) for name in fields}
        )


class Migration(migrations.Migration):
    dependencies = [("api", "0064_post_search_and_chunks")]

    operations = [
        migrations.RemoveIndex(model_name="post", name="api_post_pg_gin__ce08df_gin"),
        migrations.RemoveField(model_name="post", name="pg_gin_search_vector"),
        migrations.AddField(
            model_name="post",
            name="tokenized_title",
            field=models.TextField(default="", editable=False),
        ),
        migrations.AddField(
            model_name="post",
            name="tokenized_keywords",
            field=models.TextField(default="", editable=False),
        ),
        migrations.AddField(
            model_name="post",
            name="tokenized_meta_description",
            field=models.TextField(default="", editable=False),
        ),
        migrations.AddField(
            model_name="post",
            name="auto_keywords",
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.AddField(
            model_name="post",
            name="auto_meta_description",
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.RunPython(retokenize_posts, migrations.RunPython.noop),
        migrations.AddField(
            model_name="post",
            name="pg_gin_search_vector",
            field=models.GeneratedField(
                db_persist=True,
                expression=(
                    SearchVector("tokenized_title", config="simple", weight="A")
                    + SearchVector("tokenized_keywords", config="simple", weight="B")
                    + SearchVector(
                        "tokenized_meta_description", config="simple", weight="C"
                    )
                    + SearchVector("tokenized_content", config="simple", weight="D")
                ),
                output_field=SearchVectorField(),
            ),
        ),
        migrations.AddIndex(
            model_name="post",
            index=GinIndex(
                fields=["pg_gin_search_vector"], name="api_post_pg_gin__ce08df_gin"
            ),
        ),
        migrations.AlterField(
            model_name="post",
            name="slug",
            field=models.SlugField(blank=True, max_length=100, unique=True),
        ),
    ]
