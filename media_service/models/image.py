import asyncio
import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from typing import IO

from asgiref.sync import sync_to_async
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files import File
from django.db import models, transaction
from PIL import Image as PILImage
from PIL import ImageOps, JpegImagePlugin

from core.hash import calculate_blake3_hash
from media_service.constants import (
    AVIF_MASTER_QUALITY,
    IMAGE_FORMAT_EXTENSIONS,
    JPEG_MASTER_FALLBACK_QUALITY,
    RESPONSIVE_IMAGE_WIDTHS,
    WEBP_MASTER_QUALITY,
)
from media_service.exiftool import AsyncExifTool, SyncExifTool
from media_service.inspection import ImageInspection, ainspect_image, inspect_image

from .base import BaseModel

# Create your models here.

logger = logging.getLogger(__name__)

_ICC_SUPPORTED_FORMATS = frozenset({"JPEG", "PNG", "WEBP", "AVIF", "HEIF", "TIFF"})
_JPEGTRAN_ORIENTATION_ARGS: dict[int, tuple[str, ...]] = {
    2: ("-flip", "horizontal"),
    3: ("-rotate", "180"),
    4: ("-flip", "vertical"),
    5: ("-transpose",),
    6: ("-rotate", "90"),
    7: ("-transverse",),
    8: ("-rotate", "270"),
}


@lru_cache(maxsize=1)
def _jpegtran_path() -> str | None:
    return shutil.which("jpegtran")


# image resource upload path. do not make any changes.
# Django ORM may break (because 0047 migration hardcode the function path)
# or, move there functions into 0047 migration?
def image_raw_upload_path(instance: "ImageResource", filename: str) -> str:
    """
    Generate upload path for images using checksum-based directory structure.
    Prevent too many files in a single directory by sharding into sub dirs.
    """
    ext = os.path.splitext(filename)[-1].lower()
    return (
        f"images/raw/"
        f"{instance.checksum[:2]}/"
        f"{instance.checksum[2:4]}/"
        f"{instance.checksum}{ext}"
    )


def image_thumbnail_upload_path(instance: "ImageResource", filename: str) -> str:
    ext = os.path.splitext(filename)[-1].lower()
    return (
        f"images/thumbnails/"
        f"{instance.checksum[:2]}/"
        f"{instance.checksum[2:4]}/"
        f"{instance.checksum}{ext}"
    )


def image_avif_upload_path(instance: "ImageResource", filename: str) -> str:
    return (
        f"images/avif/"
        f"{instance.checksum[:2]}/"
        f"{instance.checksum[2:4]}/"
        f"{instance.checksum}.avif"
    )


def image_webp_upload_path(instance: "ImageResource", filename: str) -> str:
    return (
        f"images/webp/"
        f"{instance.checksum[:2]}/"
        f"{instance.checksum[2:4]}/"
        f"{instance.checksum}.webp"
    )


# TODO: add a very fast image tool to check if image size is too large
#       & generate a suitable size image (writen in Rust?)
class ImageResource(BaseModel):
    """single physical file"""

    # checksum
    checksum = models.CharField(max_length=64, unique=True)

    # files
    file = models.ImageField(upload_to=image_raw_upload_path, null=False, blank=False)
    # other files auto generate by django signal & celery task
    avif_file = models.ImageField(
        upload_to=image_avif_upload_path, null=True, blank=True
    )
    webp_file = models.ImageField(
        upload_to=image_webp_upload_path, null=True, blank=True
    )
    thumbnail = models.ImageField(
        upload_to=image_thumbnail_upload_path, null=True, blank=True
    )

    # low quality image placeholder, base64 encoded text
    placeholder = models.TextField(blank=True, default="")

    # attribute
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    size = models.PositiveIntegerField()
    mime_type = models.CharField(max_length=50)

    is_processed = models.BooleanField(default=False)
    responsive_variants_enabled = models.BooleanField(default=False)

    @property
    def avif_url(self) -> str | None:
        return self.avif_file.url if self.avif_file else None

    @property
    def webp_url(self) -> str | None:
        return self.webp_file.url if self.webp_file else None

    @property
    def thumbnail_url(self) -> str | None:
        return self.thumbnail.url if self.thumbnail else None

    class Meta:
        indexes = [models.Index(fields=["checksum"])]

    @dataclass
    class ImageResourceMeta:
        width: int
        height: int
        size: int
        mime_type: str

    def responsive_srcsets(self) -> dict[str, str]:
        grouped: dict[str, list[str]] = {
            ImageVariant.Format.AVIF: [],
            ImageVariant.Format.WEBP: [],
        }

        for variant in self.variants.all():
            if variant.file:
                grouped[variant.format].append(f"{variant.file.url} {variant.width}w")

        return {
            image_format: ", ".join(values)
            for image_format, values in grouped.items()
            if values
        }

    def has_complete_responsive_variants(self) -> bool:
        widths = {min(width, self.width) for width in RESPONSIVE_IMAGE_WIDTHS}
        expected = {
            (image_format, width)
            for image_format in (ImageVariant.Format.AVIF, ImageVariant.Format.WEBP)
            for width in widths
        }
        existing = set(self.variants.exclude(file="").values_list("format", "width"))
        return expected.issubset(existing)


def image_variant_update_path(instance: "ImageVariant", filename: str) -> str:
    checksum = instance.resource.checksum
    return (
        f"images/responsive/{instance.format}/"
        f"{checksum[:2]}/{checksum[2:4]}/"
        f"{checksum}-{instance.width}.{instance.format}"
    )


# INFO: about the image variant
#       this variant used for generate website UI image.
#       DO NOT use it for those used in blog post. (it maybe unclear)
class ImageVariant(BaseModel):
    class Format(models.TextChoices):
        AVIF = "avif", "AVIF"
        WEBP = "webp", "WEBP"

    resource = models.ForeignKey(
        ImageResource, on_delete=models.CASCADE, related_name="variants"
    )
    file = models.ImageField(upload_to=image_variant_update_path)

    format = models.CharField(max_length=8, choices=Format)
    width = models.PositiveIntegerField()
    height = models.PositiveIntegerField()
    size = models.PositiveIntegerField()

    class Meta:
        ordering = ["format", "width"]
        constraints = [
            models.UniqueConstraint(
                fields=["resource", "format", "width"],
                name="unique_image_responsive_variant",
            )
        ]


@dataclass(slots=True)
class PreparedImage:
    content: BytesIO
    checksum: str
    width: int
    height: int
    size: int
    mime_type: str
    image_format: str

    def close(self) -> None:
        self.content.close()

    def __enter__(self) -> "PreparedImage":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()


# Create your models here.
class Image(BaseModel):
    """logical image file"""

    resource = models.ForeignKey(
        ImageResource, on_delete=models.CASCADE, related_name="references"
    )

    # image file info
    original_name = models.CharField(max_length=255, blank=True)

    # uploader (use django contenttype framework)
    # doc: https://docs.djangoproject.com/en/6.0/ref/contrib/contenttypes/
    # why polymorphic?
    #  an image may uploaded by guest who upload an image on the post comment
    #  or, an admin who want to add an image on django admin panel
    uploader_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
    )
    uploader_id = models.CharField(max_length=36)
    uploader = GenericForeignKey("uploader_type", "uploader_id")

    # Markdown meta info
    alt_text = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)

    # image metadata
    metadata = models.JSONField(default=dict, blank=True, null=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.original_name or f"Image {self.id}"

    @property
    def url(self) -> str:
        return self.resource.file.url

    @classmethod
    def prepare_file(cls, content: IO[bytes], filename: str) -> PreparedImage:
        # 0. extract basic info and verify file integrity
        try:
            inspection = inspect_image(content)
        except ValidationError:
            raise
        except Exception as exc:
            raise ValidationError(
                "Unrecognizable image file or file is corrupted"
            ) from exc

        # 0.5. normalize orientation
        try:
            normalized_io = cls._normalize_static_orientation(content, inspection)
            content_for_cleaning = normalized_io or content
        except ValidationError:
            raise
        except Exception as e:
            logger.warning(f"Could not process image: {e}")
            raise ValidationError("Could not normalize image orientation")

        # TODO: some photography may needs keep some EXIF
        # 1. clean metadata
        canonical_ext = IMAGE_FORMAT_EXTENSIONS.get(inspection.image_format.upper(), "")
        clean_filename = f"input{canonical_ext}" if canonical_ext else filename
        cleaned_io: BytesIO | None = None
        try:
            cleaned_io = cls._process_clean_metadata(
                content_for_cleaning,
                clean_filename,
                already_cleaned=normalized_io is not None,
            )
            del content
        except Exception as e:
            logger.warning(f"Could not process image: {e}")
            raise ValidationError("Could not clean image metadata")
        finally:
            # close this to reduce peak memory usage
            if normalized_io is not None and cleaned_io is not normalized_io:
                normalized_io.close()

        try:
            # 2. checksum
            checksum = cls._calculate_file_checksum(cleaned_io)
            final_inspection = inspect_image(cleaned_io)
            cleaned_io.seek(0)
            return PreparedImage(
                content=cleaned_io,
                checksum=checksum,
                width=final_inspection.width,
                height=final_inspection.height,
                size=cleaned_io.getbuffer().nbytes,
                mime_type=final_inspection.mime_type,
                image_format=final_inspection.image_format,
            )
        except Exception:
            cleaned_io.close()
            raise

    @classmethod
    async def aprepare_file(cls, content: IO[bytes], filename: str) -> PreparedImage:
        # 0. verify
        try:
            inspection = await ainspect_image(content)
        except ValidationError:
            raise
        except Exception as exc:
            raise ValidationError(
                "Unrecognizable image file or file is corrupted"
            ) from exc

        # 0.5. normalize orientation
        try:
            normalized_io = await cls._anormalize_static_orientation(
                content, inspection
            )
            content_for_cleaning = normalized_io or content
        except ValidationError:
            raise
        except Exception as e:
            logger.warning(f"Could not process image: {e}")
            raise ValidationError("Could not normalize image orientation")

        # 1. clean EXIF data
        canonical_ext = IMAGE_FORMAT_EXTENSIONS.get(inspection.image_format.upper(), "")
        clean_filename = f"input{canonical_ext}" if canonical_ext else filename
        cleaned_io: BytesIO | None = None
        try:
            cleaned_io = await cls._aprocess_clean_metadata(
                content_for_cleaning,
                clean_filename,
                already_cleaned=normalized_io is not None,
            )
            del content
        except Exception as e:
            logger.warning(f"Could not process image (async): {e}")
            raise ValidationError("Could not clean image metadata")
        finally:
            if normalized_io is not None and cleaned_io is not normalized_io:
                normalized_io.close()

        try:
            # 2. checksum
            checksum = await cls._acalculate_file_checksum(cleaned_io)
            final_inspection = await ainspect_image(cleaned_io)
            cleaned_io.seek(0)
            return PreparedImage(
                content=cleaned_io,
                checksum=checksum,
                width=final_inspection.width,
                height=final_inspection.height,
                size=cleaned_io.getbuffer().nbytes,
                mime_type=final_inspection.mime_type,
                image_format=final_inspection.image_format,
            )
        except Exception:
            cleaned_io.close()
            raise

    # DRY principle
    # read: https://docs.djangoproject.com/en/6.0/misc/design-philosophies/#don-t-repeat-yourself-dry
    @classmethod
    def create_from_file(
        cls,
        content: IO[bytes],
        filename: str,
        alt_text: str = "",
        description: str = "",
        uploader: models.Model | None = None,
        metadata: dict | None = None,
    ) -> tuple["Image", ImageResource, bool]:

        # NOTE: There are some problem here
        #  1. image workflow is too long & complex, sync blocking in front, reduce QPS.
        #  2. if calculate hash only, EXIF clean and duplicates removing will invalid,
        #     and hash remap is too unelegant.
        #  Feature-rich & High-concurrency can't have it both ways?
        #  just like CAP theorem?

        prepared = cls.prepare_file(content, filename)
        res_meta = ImageResource.ImageResourceMeta(
            prepared.width,
            prepared.height,
            prepared.size,
            prepared.mime_type,
        )
        canonical_ext = IMAGE_FORMAT_EXTENSIONS.get(prepared.image_format.upper(), "")
        storage_filename = (
            f"{prepared.checksum}{canonical_ext}" if canonical_ext else filename
        )
        try:
            return cls._create_from_file__write_db(
                cleaned_io=prepared.content,
                checksum=prepared.checksum,
                filename=filename,
                storage_filename=storage_filename,
                res_meta=res_meta,
                alt_text=alt_text,
                description=description,
                uploader=uploader,
                metadata=metadata,
            )
        except Exception:
            prepared.close()
            raise

    @classmethod
    async def acreate_from_file(
        cls,
        content: IO[bytes],
        filename: str,
        alt_text: str = "",
        description: str = "",
        uploader: models.Model | None = None,
        metadata: dict | None = None,
    ) -> tuple["Image", ImageResource, bool]:
        prepared = await cls.aprepare_file(content, filename)
        res_meta = ImageResource.ImageResourceMeta(
            prepared.width,
            prepared.height,
            prepared.size,
            prepared.mime_type,
        )
        canonical_ext = IMAGE_FORMAT_EXTENSIONS.get(prepared.image_format.upper(), "")
        storage_filename = (
            f"{prepared.checksum}{canonical_ext}" if canonical_ext else filename
        )
        try:
            return await cls._acreate_from_file__write_db(
                cleaned_io=prepared.content,
                checksum=prepared.checksum,
                filename=filename,
                storage_filename=storage_filename,
                res_meta=res_meta,
                alt_text=alt_text,
                description=description,
                uploader=uploader,
                metadata=metadata,
            )
        except Exception:
            prepared.close()
            raise

    # --- verify & normalize ---

    # REFAC: tooooooo many indent
    @classmethod
    def _normalize_static_orientation(
        cls,
        content: IO[bytes],
        inspection: ImageInspection,
    ):
        if inspection.is_animated:
            if inspection.orientation != 1:
                # too complex
                raise ValidationError(
                    "Animated images with EXIF orientation are not supported"
                )
            return None

        if inspection.orientation == 1:
            return None

        if inspection.image_format == "JPEG":
            lossless_io = cls._lossless_rotate_jpeg(content, inspection.orientation)
            if lossless_io is not None:
                return lossless_io

        content.seek(0)
        try:
            with PILImage.open(content) as source:
                save_options = cls._build_master_save_options(
                    source, inspection.image_format
                )
                normalized = ImageOps.exif_transpose(source)
                normalized_io = BytesIO()

                # normalized orientation
                try:
                    normalized.save(
                        normalized_io,
                        format=inspection.image_format,
                        **save_options,
                    )
                except Exception:
                    normalized_io.close()
                    raise
                finally:
                    normalized.close()

                normalized_io.seek(0)
                return normalized_io
        finally:
            content.seek(0)

    @classmethod
    async def _anormalize_static_orientation(
        cls, content: IO[bytes], inspection: ImageInspection
    ):
        return await asyncio.to_thread(
            cls._normalize_static_orientation, content, inspection
        )

    # --- clean metadata ---

    @classmethod
    def _process_clean_metadata_fallback(cls, content: IO[bytes]) -> BytesIO:
        content.seek(0)

        with PILImage.open(content) as img:
            image_format = img.format
            save_options = cls._build_master_save_options(img, image_format)
            cleaned_io = BytesIO()
            if getattr(img, "is_animated", False):
                save_options["save_all"] = True
            img.save(cleaned_io, format=img.format, **save_options)

        cleaned_io.seek(0)
        return cleaned_io

    @classmethod
    def _process_clean_metadata(
        cls,
        content: IO[bytes],
        filename: str,
        *,
        already_cleaned: bool = False,
    ) -> BytesIO:
        content.seek(0)

        if already_cleaned:
            if not isinstance(content, BytesIO):
                raise TypeError("Already-cleaned content must be BytesIO")
            cleaned_io = content
        elif SyncExifTool.is_available():
            # SyncExifTool, no PIL re-encoding, more efficient
            cleaned_io = SyncExifTool().clean(content, filename=filename)
        else:
            # fallback
            cleaned_io = cls._process_clean_metadata_fallback(content)

        cleaned_io.seek(0)
        return cleaned_io

    @classmethod
    async def _aprocess_clean_metadata(
        cls,
        content: IO[bytes],
        filename: str,
        *,
        already_cleaned: bool = False,
    ) -> BytesIO:
        content.seek(0)

        if already_cleaned:
            if not isinstance(content, BytesIO):
                raise TypeError("Already-cleaned content must be BytesIO")
            cleaned_io = content
        elif await AsyncExifTool().is_available():
            cleaned_io = await AsyncExifTool().clean(content, filename)
        else:
            cleaned_io = await asyncio.to_thread(
                cls._process_clean_metadata_fallback,
                content,
            )

        cleaned_io.seek(0)
        return cleaned_io

    # --- checksum ---

    @staticmethod
    def _calculate_file_checksum(cleaned_io: IO) -> str:
        return calculate_blake3_hash(cleaned_io)

    @staticmethod
    async def _acalculate_file_checksum(cleaned_io: IO) -> str:
        return await asyncio.to_thread(calculate_blake3_hash, cleaned_io)

    # --- db ---

    @classmethod
    @transaction.atomic
    def _create_from_file__write_db(
        cls,
        *,
        cleaned_io: BytesIO,
        checksum: str,
        filename: str,
        storage_filename: str | None = None,
        res_meta: ImageResource.ImageResourceMeta,
        alt_text: str,
        description: str,
        uploader: models.Model | None,
        metadata: dict | None,
    ) -> tuple["Image", ImageResource, bool]:
        if uploader is not None:
            content_type = ContentType.objects.get_for_model(uploader)
        else:
            content_type = None

        effective_storage_name = storage_filename or filename
        cleaned_io.seek(0)
        upload_file = File(cleaned_io, name=effective_storage_name)
        upload_file.content_type = res_meta.mime_type
        img_res, created = ImageResource.objects.get_or_create(
            checksum=checksum,
            defaults={
                "file": upload_file,
                "width": res_meta.width,
                "height": res_meta.height,
                "size": res_meta.size,
                "mime_type": res_meta.mime_type,
            },
        )

        # if the img has been deleted but resource record exist, re-upload it
        if not created and not img_res.file.storage.exists(img_res.file.name):
            cleaned_io.seek(0)
            reupload_file = File(cleaned_io, name=effective_storage_name)
            reupload_file.content_type = res_meta.mime_type
            stored_name = img_res.file.storage.save(img_res.file.name, reupload_file)
            if stored_name != img_res.file.name:
                img_res.file.name = stored_name
                img_res.save(update_fields=["file"])

        img = cls.objects.create(
            resource=img_res,
            original_name=filename[:255],
            uploader_type=content_type,
            uploader_id=uploader.pk if uploader else None,
            alt_text=alt_text,
            description=description,
            metadata=metadata or {},
        )
        return img, img_res, created

    @classmethod
    async def _acreate_from_file__write_db(
        cls,
        *,
        cleaned_io: BytesIO,
        checksum: str,
        filename: str,
        storage_filename: str | None = None,
        res_meta: ImageResource.ImageResourceMeta,
        alt_text: str,
        description: str,
        uploader: models.Model | None,
        metadata: dict | None,
    ) -> tuple["Image", ImageResource, bool]:
        return await sync_to_async(cls._create_from_file__write_db)(
            cleaned_io=cleaned_io,
            checksum=checksum,
            filename=filename,
            storage_filename=storage_filename,
            res_meta=res_meta,
            alt_text=alt_text,
            description=description,
            uploader=uploader,
            metadata=metadata,
        )

    # --- helper ---

    @staticmethod
    def _build_master_save_options(source: PILImage.Image, image_format: str) -> dict:
        options: dict = {}
        if image_format == "JPEG":
            options["optimize"] = True
            qtables = getattr(source, "quantization", None)
            if qtables:
                options["qtables"] = qtables
            else:
                options["quality"] = JPEG_MASTER_FALLBACK_QUALITY

            sampling = JpegImagePlugin.get_sampling(source)
            if sampling != -1:
                options["subsampling"] = sampling
        elif image_format == "WEBP":
            options["quality"] = WEBP_MASTER_QUALITY
            options["method"] = 4
        elif image_format in {"AVIF", "HEIF"}:
            options["quality"] = AVIF_MASTER_QUALITY

        if image_format in _ICC_SUPPORTED_FORMATS:
            icc_profile = source.info.get("icc_profile")
            if icc_profile:
                options["icc_profile"] = icc_profile

        return options

    @staticmethod
    def _lossless_rotate_jpeg(content: IO[bytes], orientation: int):
        jpegtran = _jpegtran_path()
        transform_args = _JPEGTRAN_ORIENTATION_ARGS.get(orientation)
        if not jpegtran or not transform_args:
            return None

        content.seek(0)
        try:
            raw_bytes = content.read()
            result = subprocess.run(
                [
                    jpegtran,
                    "-perfect",
                    "-optimize",
                    "-copy",
                    "icc",
                    *transform_args,
                ],
                input=raw_bytes,
                capture_output=True,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("jpegtran lossless rotation failed: %s", exc)
            return None
        finally:
            content.seek(0)

        if result.returncode != 0 or not result.stdout:
            logger.debug(
                "jpegtran lossless rotation skipped (rc=%s): %s",
                result.returncode,
                result.stderr.decode("utf-8", errors="ignore").strip(),
            )
            return None

        return BytesIO(result.stdout)
