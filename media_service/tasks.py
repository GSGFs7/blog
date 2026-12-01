import base64
import logging
import warnings
from contextlib import contextmanager
from io import BytesIO

from celery import shared_task
from celery.exceptions import SoftTimeLimitExceeded
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image as PILImage
from PIL import ImageFilter

from media_service.constants import RESPONSIVE_IMAGE_WIDTHS, allowed_pil_formats
from media_service.inspection import inspect_image
from media_service.models import ImageResource, ImageVariant

logger = logging.getLogger(__name__)

IMAGE_SAFETY_ERRORS = (
    ValidationError,
    PILImage.DecompressionBombWarning,
    PILImage.DecompressionBombError,
)


@contextmanager
def open_checked_image(resource: ImageResource):
    with resource.file.open("rb") as source:
        inspect_image(source)
        source.seek(0)

        with warnings.catch_warnings(record=False):
            warnings.simplefilter("error", PILImage.DecompressionBombWarning)

            with PILImage.open(
                source,
                formats=allowed_pil_formats(),
            ) as image:
                yield image


@shared_task(soft_time_limit=45, time_limit=60, acks_late=False)
def process_image(image_resource_id: int, force: bool = False):
    """Generate optimized versions (WebP, AVIF) and thumbnail for an image."""
    try:
        image_res_obj = ImageResource.objects.get(id=image_resource_id)

        if not force and image_res_obj.is_processed:
            return

        # PIL only close its own fd, Django FieldFile is still opened.
        # explicit call to close it.
        with open_checked_image(image_res_obj) as img:
            # AVIF
            if force or not image_res_obj.avif_file:
                try:
                    buffer = BytesIO()  # in memory
                    save_optimized_image(img, buffer, "AVIF", 80)

                    data = buffer.getvalue()
                    # filename also use raw image check sum
                    filename = f"{image_res_obj.checksum}.avif"

                    image_res_obj.avif_file.save(
                        filename, ContentFile(data), save=False
                    )

                    logger.info(f"Successfully generated AVIF for {image_resource_id}")
                except IMAGE_SAFETY_ERRORS:
                    raise
                except SoftTimeLimitExceeded:
                    raise
                except Exception as e:
                    logger.warning(
                        f"Could not generate AVIF for {image_resource_id}: {e}"
                    )

            # WebP
            if force or not image_res_obj.webp_file:
                try:
                    buffer = BytesIO()
                    save_optimized_image(img, buffer, "WEBP", 80)

                    data = buffer.getvalue()
                    filename = f"{image_res_obj.checksum}.webp"

                    image_res_obj.webp_file.save(
                        filename, ContentFile(data), save=False
                    )

                    logger.info(f"Successfully generated WebP for {image_resource_id}")
                except IMAGE_SAFETY_ERRORS:
                    raise
                except SoftTimeLimitExceeded:
                    raise
                except Exception as e:
                    logger.warning(
                        f"Could not generate WebP for {image_resource_id}: {e}"
                    )

            # Thumbnail, AVIF default
            if force or not image_res_obj.thumbnail:
                try:
                    thumb_img = img.copy()
                    thumb_img.thumbnail((300, 300))

                    buffer = BytesIO()
                    thumb_img.save(buffer, format="AVIF", quality=60)
                    data = buffer.getvalue()
                    filename = f"{image_res_obj.checksum}_thumb.avif"

                    image_res_obj.thumbnail.save(
                        filename, ContentFile(data), save=False
                    )

                    logger.info(
                        f"Successfully generated thumbnail for {image_resource_id}"
                    )
                except IMAGE_SAFETY_ERRORS:
                    raise
                except SoftTimeLimitExceeded:
                    raise
                except Exception as e:
                    logger.warning(
                        f"Failed to generate thumbnail for {image_resource_id}: {e}"
                    )

            if force or not image_res_obj.placeholder:
                try:
                    placeholder = img.convert("RGBA")
                    placeholder.thumbnail((32, 32))
                    placeholder = placeholder.filter(ImageFilter.GaussianBlur(radius=2))

                    buffer = BytesIO()
                    placeholder.save(buffer, format="WEBP", quality=30)

                    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
                    encoded_img = f"data:image/webp;base64,{encoded}"
                    image_res_obj.placeholder = encoded_img
                except IMAGE_SAFETY_ERRORS:
                    raise
                except SoftTimeLimitExceeded:
                    raise
                except Exception as e:
                    logger.warning(
                        f"Failed to generate placeholder for {image_resource_id}: {e}"
                    )

            image_res_obj.is_processed = all(
                (
                    image_res_obj.avif_file,
                    image_res_obj.webp_file,
                    image_res_obj.thumbnail,
                    image_res_obj.placeholder,
                )
            )
            # save updated fields only
            # avoid race conditions
            image_res_obj.save(
                update_fields=[
                    "avif_file",
                    "webp_file",
                    "thumbnail",
                    "placeholder",
                    "is_processed",
                    "updated_at",
                ]
            )
    except ImageResource.DoesNotExist:
        logger.error(f"Image not found: {image_resource_id}")
    except IMAGE_SAFETY_ERRORS as exc:
        logger.warning("Rejected image resource %s: %s", image_resource_id, exc)
    except SoftTimeLimitExceeded:
        raise
    except Exception as e:
        logger.error(f"Error processing image {image_resource_id}: {e}")


@shared_task(soft_time_limit=45, time_limit=60, acks_late=False)
def process_responsive_variants(image_resource_id: int):
    try:
        resource = ImageResource.objects.get(id=image_resource_id)
        if not resource.responsive_variants_enabled:
            return

        with open_checked_image(resource) as img:
            for width in target_widths(img.width):
                generate_variant(
                    resource,
                    img,
                    width,
                    ImageVariant.Format.AVIF,
                    "AVIF",
                    50,
                )
                generate_variant(
                    resource,
                    img,
                    width,
                    ImageVariant.Format.WEBP,
                    "WEBP",
                    80,
                )
    except ImageResource.DoesNotExist:
        logger.error(f"Image not found: {image_resource_id}")
    except IMAGE_SAFETY_ERRORS as exc:
        logger.warning("Rejected image resource %s: %s", image_resource_id, exc)
    except SoftTimeLimitExceeded:
        raise
    except Exception as e:
        logger.error(
            f"Error processing responsive variants for {image_resource_id}: {e}"
        )


def target_widths(original_width: int) -> list[int]:
    return sorted({min(width, original_width) for width in RESPONSIVE_IMAGE_WIDTHS})


def save_optimized_image(
    source: PILImage.Image,
    buffer: BytesIO,
    image_format: str,
    quality: int,
    size: tuple[int, int] | None = None,
):
    if not getattr(source, "is_animated", False):
        if size is None or source.size == size:
            source.save(buffer, format=image_format, quality=quality)
        else:
            with source.resize(size, PILImage.Resampling.LANCZOS) as resized:
                resized.save(buffer, format=image_format, quality=quality)
        return

    # process animated images
    original_frame = source.tell()
    frames = []
    durations = []
    loop = source.info.get("loop", 0)
    first_frame = 1 if source.info.get("default_image", False) else 0
    try:
        for index in range(first_frame, getattr(source, "n_frames", 1)):
            source.seek(index)
            frame = source.convert("RGBA")
            if size is not None and frame.size != size:
                resized = frame.resize(size, PILImage.Resampling.LANCZOS)
                frame.close()
                frame = resized
            frames.append(frame)
            durations.append(round(source.info.get("duration", 0)))

        # save first frame & append durations
        frames[0].save(
            buffer,
            format=image_format,
            quality=quality,
            save_all=len(frames) > 1,
            append_images=frames[1:],
            duration=durations,
            loop=loop,
        )
    finally:
        for frame in frames:
            frame.close()
        source.seek(original_frame)


def generate_variant(
    resource: ImageResource,
    source: PILImage.Image,
    width: int,
    image_format: str,
    pil_format: str,
    quality: int,
):
    height = round(source.height * width / source.width)
    variant, _ = ImageVariant.objects.get_or_create(
        resource=resource,
        format=image_format,
        width=width,
        defaults={"height": height, "size": 0},
    )
    if variant.file:
        return

    buffer = BytesIO()
    save_optimized_image(source, buffer, pil_format, quality, (width, height))

    variant.height = height
    variant.size = buffer.tell()
    variant.file.save(
        f"{resource.checksum}-{width}.{image_format}",
        ContentFile(buffer.getvalue()),
        save=False,
    )
    variant.save()
