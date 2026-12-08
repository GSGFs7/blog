from functools import lru_cache
from io import BytesIO

from PIL import Image as PILImage
from PIL import ImageCms


@lru_cache(maxsize=1)
def _srgb_profile() -> ImageCms.ImageCmsProfile:
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))


def get_icc_color_space(icc_profile: bytes | None) -> str | None:
    if not icc_profile:
        return None
    try:
        profile = ImageCms.ImageCmsProfile(BytesIO(icc_profile))
        color_space = profile.profile.xcolor_space
    except Exception:
        return None
    return color_space.strip() if isinstance(color_space, str) else None


def is_rgb_icc_profile(icc_profile: bytes | None) -> bool:
    return get_icc_color_space(icc_profile) == "RGB"


def _convert_to_srgb(
    image: PILImage.Image,
    icc_profile: bytes,
    color_space: str,
) -> PILImage.Image | None:
    try:
        source_profile = ImageCms.ImageCmsProfile(BytesIO(icc_profile))
        srgb_profile = _srgb_profile()
        has_transparency = "transparency" in image.info

        if color_space == "RGB":
            if image.mode == "RGBA" or (image.mode == "RGB" and not has_transparency):
                converted = ImageCms.profileToProfile(
                    image,
                    source_profile,
                    srgb_profile,
                    outputMode=image.mode,
                )
            elif image.mode == "CMYK":
                return None
            else:
                has_alpha = image.mode in {"LA", "PA"} or has_transparency
                target_mode = "RGBA" if has_alpha else "RGB"
                with image.convert(target_mode) as rgb_image:
                    converted = ImageCms.profileToProfile(
                        rgb_image,
                        source_profile,
                        srgb_profile,
                        outputMode=target_mode,
                    )
        elif color_space == "CMYK" and image.mode == "CMYK":
            converted = ImageCms.profileToProfile(
                image,
                source_profile,
                srgb_profile,
                outputMode="RGB",
            )
        elif color_space == "GRAY" and image.mode == "L" and not has_transparency:
            converted = ImageCms.profileToProfile(
                image,
                source_profile,
                srgb_profile,
                outputMode="RGB",
            )
        elif color_space == "GRAY" and (
            image.mode == "LA" or (image.mode == "L" and has_transparency)
        ):
            la_image = image.convert("LA") if image.mode == "L" else image
            try:
                luminance, alpha = la_image.split()
                try:
                    with ImageCms.profileToProfile(
                        luminance,
                        source_profile,
                        srgb_profile,
                        outputMode="RGB",
                    ) as rgb_image:
                        converted = rgb_image.convert("RGBA")
                        converted.putalpha(alpha)
                finally:
                    luminance.close()
                    alpha.close()
            finally:
                if la_image is not image:
                    la_image.close()
        elif color_space == "Lab" and image.mode == "LAB":
            converted = ImageCms.profileToProfile(
                image,
                source_profile,
                srgb_profile,
                outputMode="RGB",
            )
        else:
            return None
    except Exception:
        return None

    if converted is None:
        return None

    converted.info.pop("icc_profile", None)
    converted.info.pop("transparency", None)
    return converted


def prepare_rgb_image_for_encoding(
    image: PILImage.Image,
    icc_profile: bytes | None = None,
    *,
    force_srgb: bool = False,
) -> tuple[PILImage.Image, bytes | None, bool]:
    if not icc_profile:
        return image, None, False

    color_space = get_icc_color_space(icc_profile)
    if color_space is None:
        return image, None, False

    if color_space == "RGB" and image.mode != "CMYK" and not force_srgb:
        return image, icc_profile, False

    converted = _convert_to_srgb(image, icc_profile, color_space)
    if converted is not None:
        return converted, None, True

    return image, None, False
