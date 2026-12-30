from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from api.markdown import Markdown
from media_service.models import ImageResource

from .models import Moment

RENDER_METADATA_FIELDS = frozenset({"avif_file", "webp_file", "placeholder"})


def refresh_moment_html(
    moment_id: int,
    *,
    renderer: Markdown | None = None,
    using: str | None = None,
) -> None:
    markdown = renderer or Markdown()
    with transaction.atomic(using=using):
        moment = (
            Moment.objects.using(using)
            .select_for_update()
            .only("pk", "content")
            .filter(pk=moment_id)
            .first()
        )
        if moment is None:
            return
        Moment.objects.using(using).filter(pk=moment.pk).update(
            content_html=markdown.render(moment.content)
        )


def refresh_inline_images(resource_id: int, *, using: str | None = None) -> None:
    moment_ids = list(
        Moment.objects.using(using)
        .filter(
            images__public_image__resource_id=resource_id,
            images__is_inline=True,
        )
        .order_by("pk")
        .values_list("pk", flat=True)
        .distinct()
    )
    renderer = Markdown()
    for moment_id in moment_ids:
        refresh_moment_html(moment_id, renderer=renderer, using=using)


@receiver(post_save, sender=ImageResource)
def refresh_processed_images(sender, instance, update_fields, using, **kwargs):
    if update_fields and RENDER_METADATA_FIELDS.intersection(update_fields):
        transaction.on_commit(
            lambda resource_id=instance.pk, db=using: refresh_inline_images(
                resource_id, using=db
            ),
            using=using,
            robust=True,
        )
