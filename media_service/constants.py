from functools import lru_cache

from PIL import Image as PILImage

IMAGE_ALLOWED_FORMAT: set[str] = {
    "image/apng",  # Animated PNG
    "image/avif",  # AV1 encoded image
    "image/bmp",  # Windows bitmap image, uncompressed, needs convert
    # DNG??? Why don't you upload camera RAW files?
    # "image/DNG",
    "image/gif",
    # HEIC(a variant of HEIF, iPhone photo format): encoded by HEVC
    "image/heic",
    "image/heic-sequence",
    # HEIF: encoded by HEVC/AV1/JPEG
    "image/heif",
    "image/heif-sequence",
    # icon? does anyone actually use this?
    # "image/x-icon",
    "image/jpeg",
    "image/jxl",  # new JPEG
    "image/png",
    # SVG is text, maybe unsafe
    # "image/svg+xml",
    # TIFF: used by many photographers, very large
    # remember to convert to another format
    "image/tiff",
    "image/webp",
}

IMAGE_FORMAT_EXTENSIONS: dict[str, str] = {
    "APNG": ".png",
    "AVIF": ".avif",
    "BMP": ".bmp",
    "GIF": ".gif",
    "HEIC": ".heic",
    "HEIF": ".heif",
    "JPEG": ".jpg",
    "JXL": ".jxl",
    "PNG": ".png",
    "TIFF": ".tiff",
    "WEBP": ".webp",
}

RESPONSIVE_IMAGE_WIDTHS = (320, 640, 1280, 1920)

# /images/raw/...
JPEG_MASTER_FALLBACK_QUALITY = 88
WEBP_MASTER_QUALITY = 85
AVIF_MASTER_QUALITY = 75
# /images/<webp|avif>/...
AVIF_IMAGE_QUALITY = 60
AVIF_THUMBNAIL_QUALITY = 50
THUMBNAIL_MAX_ICC_BYTES = 4096
WEBP_IMAGE_QUALITY = 80
# db
PLACEHOLDER_IMAGE_QUALITY = 30


@lru_cache(maxsize=1)
def allowed_pil_formats() -> tuple[str, ...]:
    PILImage.init()

    return tuple(
        image_format
        for image_format in PILImage.OPEN
        if PILImage.MIME.get(image_format) in IMAGE_ALLOWED_FORMAT
    )
