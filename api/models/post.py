from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy
from pgvector.django import HnswIndex, VectorField

from api.constants import POST_RESERVED_SLUGS
from api.utils import chinese_slugify, extract_metadata, normalize_slug

from .base import BaseModel
from .category import Category
from .tag import Tag


class Post(BaseModel):
    class LayoutTypes(models.TextChoices):
        article = "article", gettext_lazy("文章")
        poem = "poem", gettext_lazy("诗")

    # 基础信息
    title = models.CharField(
        max_length=50, unique=True, db_index=True, null=False, blank=True
    )
    content = models.TextField(blank=False, null=False, help_text="文章正文, 必填")
    layout = models.CharField(
        max_length=20,
        choices=LayoutTypes,
        default="article",
    )

    # 渲染后的内容
    content_html = models.TextField(null=True, blank=True, help_text="自动生成")
    toc = models.JSONField(null=True, blank=True, help_text="文章目录")

    # 图片相关
    cover_image = models.URLField(
        max_length=500, blank=True, null=True, help_text="文章封面图片(URL)"
    )
    header_image = models.URLField(
        max_length=500, blank=True, null=True, help_text="文章og显示图片(URL)"
    )  # The only purpose now is as og image in website metadata

    # SEO相关
    slug = models.SlugField(
        max_length=100,
        unique=True,
        blank=True,
        db_index=True,
    )
    meta_description = models.CharField(
        max_length=160,
        blank=True,
        help_text="SEO描述",
    )
    keywords = models.CharField(
        max_length=200, blank=True, help_text="文章关键词，用逗号分隔"
    )

    # 统计
    view_count = models.PositiveIntegerField(default=0, help_text="(暂时没用)")

    # 排序
    order = models.IntegerField(
        default=0, help_text="是否覆盖默认的优先级, 数值越大越靠前"
    )

    # 查询相关
    tags = models.ManyToManyField(
        Tag,
        blank=True,
        # null=True, 本来就可以为空
        default=None,
        related_name="posts",
    )  # tags 可以对多

    category = models.ForeignKey(
        Category,
        on_delete=models.SET_NULL,
        blank=True,  # 在表单中可以为空
        null=True,  # 在数据库中可以为空
        default=None,
        related_name="posts",
    )  # 只能有一个 禁止删除还有文章的分类

    # 文章状态
    status = models.CharField(
        max_length=20,
        # https://docs.djangoproject.com/zh-hans/5.1/ref/models/fields/#choices
        # 强制执行模型验证 需要提供映射关系 第一个是存储的实际值 第二个是人类可读的名称
        choices=[("draft", "草稿"), ("published", "已发布")],
        default="draft",
    )

    # 向量化搜索已迁移至 PostChunk
    # embedding = VectorField(dimensions=768, null=True, blank=True)

    # PG full-text search
    tokenized_content = models.TextField(blank=True, null=True)
    pg_gin_search_vector = models.GeneratedField(
        expression=SearchVector("title", "tokenized_content", config="simple"),
        output_field=SearchVectorField(),
        db_persist=True,
    )

    content_update_at = models.DateTimeField(
        null=False, blank=True, help_text="文章正文最后更新时间"
    )
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta(BaseModel.Meta):
        get_latest_by = ["published_at", "created_at"]
        ordering = ["-order", "-created_at"]
        indexes = [
            GinIndex(fields=["pg_gin_search_vector"]),
        ]

    def __str__(self):
        return self.title

    # rewrite save action
    # called after adminFrom (at `./admin.py`)
    @transaction.atomic  # keep atomic, all success or all failures
    def save(self, *args, update_fields=None, regenerate=False, **kwargs):
        post_metadata = extract_metadata(self.content)

        # === title ===
        if not self.title:
            self.title = post_metadata.get("title") or ""

        # === slug ===
        slug = self.slug or post_metadata.get("slug")
        self.slug = normalize_slug(str(slug)) if slug else ""
        if not self.slug and self.title:
            self.slug = chinese_slugify(self.title)
        if self.slug in POST_RESERVED_SLUGS:
            raise ValidationError(
                f"Slug '{self.slug}' is a reserved keyword and cannot be used."
            )
        if self.slug.isdigit():
            raise ValidationError(f"Slug '{self.slug}' cannot be purely numeric.")

        # === description ===
        if not self.meta_description:
            self.meta_description = post_metadata.get("description")

        # === keywords ===
        if not self.keywords:
            self.keywords = post_metadata.get("keywords")

        # === image ===
        if not self.cover_image:
            self.cover_image = post_metadata.get("cover_image")
        if not self.header_image:
            self.header_image = post_metadata.get("header_image")

        # === category ===
        if not self.category and post_metadata.get("category"):
            category = post_metadata.get("category")
            category, _ = Category.objects.get_or_create(name=category)
            self.category = category

        # === layout ===
        if layout := post_metadata.get("layout"):
            for value, label in self.LayoutTypes.choices:
                if layout == value or layout == label:
                    self.layout = value
                    break

        # === published time ===
        if self.status == "published" and self.published_at is None:
            self.published_at = timezone.now()

        refresh_embeddings = False
        if update_fields is not None:
            update_fields = set(update_fields)
        if update_fields is None or "content" in update_fields:
            refresh_embeddings = self._prepare_content(regenerate)
            if update_fields is not None:
                update_fields.update(
                    {"content_html", "toc", "content_update_at", "tokenized_content"}
                )

        # save main object, all settings above will be saved
        # after that, continue to process operations that require primary keys
        super().save(*args, update_fields=update_fields, **kwargs)

        # === tags ===
        # NOTE: This logic is already handled in PostAdminForm.clean()
        # However, it's kept here to support non-Admin post creation (e.g. scripts, API)
        # This is safe as it checks `if not self.tags.exists()` before processing
        if not self.tags.exists():  # must use `.exists()` to check it
            tags_to_set = []
            tag_list = post_metadata["tags"]
            for tag_name in tag_list:
                tag_obj, _ = Tag.objects.get_or_create(name=tag_name)
                tags_to_set.append(tag_obj)
            self.tags.set(tags_to_set)

        if refresh_embeddings:
            from api.tasks import generate_post_chunks_embedding_task

            generate_post_chunks_embedding_task.delay_on_commit(self.pk)

    def _prepare_content(self, regenerate: bool) -> bool:
        previous = None
        if self.pk is not None:
            fields = ["content", "content_update_at"]
            if not regenerate:
                fields.extend(["content_html", "toc", "tokenized_content"])
            previous = (
                Post.objects.select_for_update()
                .only(*fields)
                .filter(pk=self.pk)
                .first()
            )
        changed = previous is None or previous.content != self.content
        self.content_update_at = (
            timezone.now() if changed else previous.content_update_at
        )
        if (
            changed
            or regenerate
            or previous.content_html is None
            or previous.toc is None
            or previous.tokenized_content is None
        ):
            from api.services.post_content import generate_post_fields

            generated = generate_post_fields(self.content)
            self.content_html = generated["content_html"]
            self.toc = generated["toc"]
            self.tokenized_content = generated["tokenized_content"]
        else:
            self.content_html = previous.content_html
            self.toc = previous.toc
            self.tokenized_content = previous.tokenized_content

        return changed or regenerate


class PostChunk(BaseModel):
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="chunks")
    content = models.TextField()
    embedding = VectorField(dimensions=768)
    chunk_index = models.IntegerField()  # The order of the block in the original text

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["post", "chunk_index"], name="unique_post_chunk_index"
            )
        ]
        indexes = [
            HnswIndex(
                name="post_chunk_embedding_idx",
                fields=["embedding"],
                m=32,
                ef_construction=256,
                opclasses=["vector_cosine_ops"],
            )
        ]
