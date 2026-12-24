import logging

from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from .markdown import Markdown
from .models import Gal

logger = logging.getLogger(__name__)


@receiver(pre_save, sender=Gal)
def sync_with_vndb(sender, instance, **kwargs):
    from .vndb import query_vn

    def find_cn_title(titles):
        for title in titles:
            if title["lang"] == "zh-Hans":
                return title["title"]
        return None

    if not instance.vndb_id:
        return

    if not instance.pk or not instance.title:
        try:
            # circular import, must use signals to avoid
            res = query_vn(instance.vndb_id)
            if not res["results"]:
                return

            vn_data = res["results"][0]

            # Update the instance not the database directly
            # "{"alttitle": null, "title": "xxx"}" -> return None
            # instance.title = vn_data.get("alttitle", vn_data["title"])
            instance.title = vn_data.get("alttitle") or vn_data["title"]
            instance.title_cn = find_cn_title(vn_data.get("titles", []))
            instance.cover_image = vn_data["image"]["url"]
            instance.vndb_rating = vn_data.get("rating", None)
            # This is a pre_save signal, should not call `save()`
            # here otherwise it will cause infinite loop
        except Exception as e:
            logger.error(f"Failed to sync VNDB data({instance.vndb_id}): {e}")


@receiver(post_save, sender=Gal)
def convert_gal_markdown_to_html(sender, instance, **kwargs):
    try:
        html = Markdown().render(instance.review)
        instance.review_html = html
        Gal.objects.filter(pk=instance.pk).update(review_html=html)
    except Exception as e:
        logger.error(f"Markdown conversion failed: {e}")
