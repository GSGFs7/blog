import asyncio
import warnings
from dataclasses import dataclass
from typing import IO

from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import ExifTags
from PIL import Image as PILImage

from media_service.constants import IMAGE_ALLOWED_FORMAT, allowed_pil_formats

__all__ = [
    "ImageInspection",
    "ainspect_image",
    "inspect_frames",
    "inspect_image",
    "validate_frame_size",
]


@dataclass(frozen=True, slots=True)
class ImageInspection:
    image_format: str
    mime_type: str
    width: int
    height: int
    orientation: int
    frame_count: int

    @property
    def is_animated(self) -> bool:
        return self.frame_count > 1

    @property
    def normalized_size(self) -> tuple[int, int]:
        if self.orientation in {5, 6, 7, 8}:
            return self.height, self.width
        return self.width, self.height


def validate_frame_size(size: tuple[int, int]) -> int:
    width, height = size
    if width <= 0 or height <= 0:
        raise ValidationError("Invalid image dimensions")

    if max(width, height) > settings.MAX_IMAGE_SIDE:
        raise ValidationError("Image dimensions exceed the limit")

    pixels = width * height
    if pixels > settings.MAX_FRAME_PIXELS:
        raise ValidationError("Image frame exceeds the pixel limit")

    return pixels


def inspect_frames(source: PILImage.Image) -> int:
    frame_count = 0
    total_pixels = 0

    while True:
        try:
            source.seek(frame_count)
        except EOFError:
            break

        total_pixels += validate_frame_size(source.size)
        if total_pixels > settings.MAX_TOTAL_PIXELS:
            raise ValidationError("Image exceeds the total pixel limit")

        frame_count += 1
        if frame_count > settings.MAX_IMAGE_FRAMES:
            raise ValidationError("Image has too many frames")

    return frame_count


def inspect_image(content: IO[bytes]) -> ImageInspection:
    content.seek(0)

    try:
        with warnings.catch_warnings(record=False):
            # catch PIL's decode bomb warning
            warnings.simplefilter("error", PILImage.DecompressionBombWarning)

            with PILImage.open(content, formats=allowed_pil_formats()) as source:
                image_format = source.format
                mime_type = PILImage.MIME.get(image_format)
                if image_format is None or mime_type not in IMAGE_ALLOWED_FORMAT:
                    raise ValidationError("Not allowed image types")

                width, height = source.size
                validate_frame_size((width, height))

                orientation = source.getexif().get(ExifTags.Base.Orientation, 1)
                if not isinstance(orientation, int) or orientation not in range(1, 9):
                    orientation = 1

                frame_count = inspect_frames(source)

                inspection = ImageInspection(
                    image_format=image_format,
                    mime_type=mime_type,
                    width=width,
                    height=height,
                    orientation=orientation,
                    frame_count=frame_count,
                )

            # verify
            content.seek(0)
            with PILImage.open(content) as source:
                source.verify()

        return inspection
    except (
        PILImage.DecompressionBombWarning,
        PILImage.DecompressionBombError,
    ) as exc:
        raise ValidationError("Image exceeds the safe decoding limit") from exc
    finally:
        content.seek(0)


async def ainspect_image(content: IO[bytes]) -> ImageInspection:
    return await asyncio.to_thread(inspect_image, content)
