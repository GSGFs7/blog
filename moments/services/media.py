import logging
from typing import IO

from django.db import IntegrityError

from api.models import Guest
from media_service.constants import IMAGE_FORMAT_EXTENSIONS
from media_service.services.image import AsyncImageService
from moments.models import PrivateImage
from moments.storage import get_private_media_storage

logger = logging.getLogger(__name__)


def private_image_storage_key(checksum: str, image_format: str) -> str:
    ext = IMAGE_FORMAT_EXTENSIONS.get(image_format.upper(), "")
    return f"private/images/{checksum[:2]}/{checksum[2:4]}/{checksum}{ext}"


def etag_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    target = etag.strip().removeprefix("W/").strip()
    for raw_tag in if_none_match.split(","):
        candidate = raw_tag.strip()
        if candidate == "*":
            return True
        if candidate.removeprefix("W/").strip() == target:
            return True
    return False


class PrivateImageService:
    @staticmethod
    async def aupload_image(
        content: IO[bytes],
        filename: str,
        *,
        uploader: Guest,
        alt_text: str = "",
    ) -> tuple[PrivateImage, bool]:
        with await AsyncImageService.prepare_image(content, filename) as prepared:
            raw_bytes = prepared.content.getvalue()
            checksum = prepared.checksum
            storage_key = private_image_storage_key(checksum, prepared.image_format)
            width = prepared.width
            height = prepared.height
            size = prepared.size
            mime_type = prepared.mime_type

        storage = get_private_media_storage()

        existing = await PrivateImage.objects.filter(checksum=checksum).afirst()
        if existing is not None:
            if not await storage.aexists(existing.storage_key):
                etag = await storage.aput(
                    existing.storage_key,
                    raw_bytes,
                    content_type=existing.mime_type,
                )
                if etag and etag != existing.etag:
                    existing.etag = etag
                    await existing.asave(update_fields=["etag", "updated_at"])
            return existing, False

        etag = await storage.aput(storage_key, raw_bytes, content_type=mime_type)
        try:
            private_image = await PrivateImage.objects.acreate(
                checksum=checksum,
                storage_key=storage_key,
                original_name=filename[:255],
                alt_text=alt_text[:255],
                uploader=uploader,
                width=width,
                height=height,
                size=size,
                mime_type=mime_type,
                etag=etag,
            )
            return private_image, True
        except IntegrityError:
            existing = await PrivateImage.objects.filter(checksum=checksum).afirst()
            if existing is not None:
                return existing, False
            raise
        except Exception:
            logger.warning(
                "PrivateImage DB insert failed after writing object %s; "
                "retaining shared checksum object for deferred orphan cleanup",
                storage_key,
            )
            raise
