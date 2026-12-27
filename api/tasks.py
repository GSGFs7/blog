import logging

from celery import shared_task
from django.core.mail import mail_admins
from django.db import transaction
from django.utils import timezone

from .ml_model import get_ml_model
from .models import Gal, Guest, Post, PostChunk
from .services.avatar import (
    AvatarRetryableError,
    AvatarService,
    AvatarValidationError,
)
from .services.post_content import regenerate_post_content
from .text_chunking import chunk_text
from .vndb import query_vn

logger = logging.getLogger(__name__)


UPDATE_VNDB_INTERVAL: int = 60 * 60 * 24 * 7  # Updated every 7 days


# TODO: updated field configable
@shared_task
def sync_vndb_data():
    """
    Celery task to synchronize VNDB data.
    """
    logger.info("开始同步 VNDB 数据...")
    entries = Gal.objects.all()
    current_time = timezone.now().timestamp()

    for entry in entries:
        if current_time - entry.updated_at.timestamp() < UPDATE_VNDB_INTERVAL:
            logger.info(f"跳过最近已更新: {entry.vndb_id}")
            continue

        try:
            data = query_vn(entry.vndb_id)

            if "results" in data and data["results"]:
                vn_data = data["results"][0]
                # alt_title = vn_data.get("alttitle", None)
                # if alt_title and isinstance(alt_title, str) and alt_title.strip():
                #     entry.title = alt_title
                # else:
                #     entry.title = vn_data["title"]
                # title_cn = None
                # for title in vn_data.get("titles", []):
                #     if title["lang"] == "zh-Hans":
                #         title_cn = title["title"]
                #         break
                # entry.title_cn = title_cn
                # entry.cover_image = vn_data["image"]["url"]
                entry.vndb_rating = vn_data.get("rating", None)  # rating only

                entry.save()
            else:
                logger.warning(f"未找到 VNDB 数据: {entry.vndb_id}")
                continue
        except Exception as e:
            logger.error(f"查询 VNDB 数据失败: {entry.vndb_id}, 错误: {e}")
            continue
    logger.info("VNDB 数据同步完成。")


@shared_task
def mail_admins_task(subject: str, message: str):
    try:
        mail_admins(subject, message)
        logging.info("Success mail admin")
    except Exception as e:
        logging.warning(f"Mail admin failed: {e}")


@shared_task
def regenerate_post_content_task(post_id: int):
    if regenerate_post_content(post_id):
        generate_post_chunks_embedding_task.delay_on_commit(post_id)


@shared_task
def rerender_post_markdown_task(post_id: int):
    regenerate_post_content(post_id, markdown_only=True)


@shared_task
def generate_post_chunks_embedding_task(post_id: int):
    posts = Post.objects.filter(pk=post_id).values_list("title", "content")
    snapshot = posts.first()
    if snapshot is None:
        return

    title, content = snapshot
    text_chunks = chunk_text(content)
    vectors = (
        get_ml_model().embed_documents(text_chunks, title=title) if text_chunks else []
    )
    new_chunks = [
        PostChunk(post_id=post_id, content=text, embedding=vector, chunk_index=i)
        for i, (text, vector) in enumerate(zip(text_chunks, vectors, strict=True))
    ]

    with transaction.atomic():
        if posts.select_for_update().first() != snapshot:
            return
        PostChunk.objects.filter(post_id=post_id).delete()
        PostChunk.objects.bulk_create(new_chunks)


@shared_task
def generate_search_embedding_task(query: str):
    """
    Celery task to generate embedding for search query.
    """
    try:
        model = get_ml_model()
        return model.embed_query(query)
    except Exception as e:
        logger.error(f"生成搜索 embedding 失败: {query[:50]}, 错误: {e}")
        raise


@shared_task(
    autoretry_for=(AvatarRetryableError,),
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
    soft_time_limit=20,
    time_limit=30,
)
def sync_guest_avatar_task(guest_id: str, source_url: str) -> str | None:
    try:
        guest = Guest.objects.get(pk=guest_id)
    except Guest.DoesNotExist:
        return None

    expected_avatar_id = guest.avatar_id
    expected_source_url = guest.avatar_source_url
    if expected_source_url and expected_source_url != source_url:
        return None

    try:
        mirrored = AvatarService().mirror(source_url)
    except AvatarValidationError as exc:
        logger.warning("Skipping invalid avatar for guest %s: %s", guest_id, exc)
        return None

    updated = Guest.objects.filter(
        pk=guest_id,
        avatar_id=expected_avatar_id,
        avatar_source_url=expected_source_url,
    ).update(
        avatar=mirrored,
        avatar_source_url=source_url,
        updated_at=timezone.now(),
    )
    if not updated:
        return None
    return mirrored.url
