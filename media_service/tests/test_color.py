from io import BytesIO

from django.test import SimpleTestCase
from PIL import Image as PILImage
from PIL import ImageCms

from media_service.color import (
    get_icc_color_space,
    is_rgb_icc_profile,
    prepare_rgb_image_for_encoding,
)
from media_service.services.mirror import COMMENT_IMAGE_PROFILE, _ImageNormalizer


def _build_swapped_rgb_icc() -> bytes:
    srgb_bytes = bytearray(
        ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    )
    r_idx = srgb_bytes.index(b"rXYZ")
    g_idx = srgb_bytes.index(b"gXYZ")
    srgb_bytes[r_idx : r_idx + 4] = b"gXYZ"
    srgb_bytes[g_idx : g_idx + 4] = b"rXYZ"
    return bytes(srgb_bytes)


class ColorProfileHelperTest(SimpleTestCase):
    def setUp(self):
        self.rgb_icc = ImageCms.ImageCmsProfile(
            ImageCms.createProfile("sRGB")
        ).tobytes()
        self.swapped_rgb_icc = _build_swapped_rgb_icc()
        self.lab_icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()

    def test_icc_color_space_detection(self):
        self.assertEqual(get_icc_color_space(self.rgb_icc), "RGB")
        self.assertEqual(get_icc_color_space(self.lab_icc), "Lab")
        self.assertIsNone(get_icc_color_space(None))
        self.assertIsNone(get_icc_color_space(b""))
        self.assertIsNone(get_icc_color_space(b"invalid-icc"))

        self.assertTrue(is_rgb_icc_profile(self.rgb_icc))
        self.assertFalse(is_rgb_icc_profile(self.lab_icc))
        self.assertFalse(is_rgb_icc_profile(b"invalid-icc"))

    def test_prepare_preserves_rgb_icc_without_copying(self):
        image = PILImage.new("RGB", (16, 16), (220, 40, 20))
        prepared, output_icc, owns_prepared = prepare_rgb_image_for_encoding(
            image, self.swapped_rgb_icc
        )
        self.assertIs(prepared, image)
        self.assertEqual(output_icc, self.swapped_rgb_icc)
        self.assertFalse(owns_prepared)

    def test_prepare_force_srgb_converts_pixels_and_strips_icc(self):
        image = PILImage.new("RGBA", (16, 16), (220, 40, 20, 128))
        image.info["icc_profile"] = self.swapped_rgb_icc

        prepared, output_icc, owns_prepared = prepare_rgb_image_for_encoding(
            image, self.swapped_rgb_icc, force_srgb=True
        )
        self.addCleanup(prepared.close)

        self.assertTrue(owns_prepared)
        self.assertIsNone(output_icc)
        self.assertNotIn("icc_profile", prepared.info)
        self.assertEqual(prepared.getpixel((0, 0)), (40, 220, 20, 128))

    def test_prepare_force_srgb_preserves_rgb_transparency_color_key(self):
        buf = BytesIO()
        src = PILImage.new("RGB", (16, 16), (220, 40, 20))
        src.putpixel((15, 15), (10, 20, 200))
        src.save(
            buf,
            format="PNG",
            transparency=(220, 40, 20),
            icc_profile=self.swapped_rgb_icc,
        )
        buf.seek(0)

        with PILImage.open(buf) as opened:
            prepared, output_icc, owns_prepared = prepare_rgb_image_for_encoding(
                opened, opened.info.get("icc_profile"), force_srgb=True
            )
            self.addCleanup(prepared.close)

        self.assertTrue(owns_prepared)
        self.assertIsNone(output_icc)
        self.assertEqual(prepared.mode, "RGBA")
        self.assertNotIn("transparency", prepared.info)
        self.assertEqual(prepared.getpixel((0, 0))[3], 0)
        self.assertEqual(prepared.getpixel((15, 15)), (20, 10, 200, 255))

    def test_prepare_drops_mismatched_or_invalid_icc(self):
        rgb_image = PILImage.new("RGB", (16, 16), (200, 100, 50))
        for bad_icc in (self.lab_icc, b"corrupt"):
            prepared, output_icc, owns_prepared = prepare_rgb_image_for_encoding(
                rgb_image, bad_icc
            )
            self.assertIs(prepared, rgb_image)
            self.assertIsNone(output_icc)
            self.assertFalse(owns_prepared)

        cmyk_image = PILImage.new("CMYK", (16, 16), (0, 255, 255, 0))
        prepared, output_icc, owns_prepared = prepare_rgb_image_for_encoding(
            cmyk_image, self.rgb_icc
        )
        self.assertIs(prepared, cmyk_image)
        self.assertIsNone(output_icc)
        self.assertFalse(owns_prepared)

    def test_mirror_normalizer_preserves_rgb_icc_and_drops_non_rgb_icc(self):
        normalizer = _ImageNormalizer()

        static_buf = BytesIO()
        PILImage.new("RGB", (64, 48), (220, 40, 20)).save(
            static_buf, format="PNG", icc_profile=self.swapped_rgb_icc
        )
        static_result = normalizer.normalize(
            static_buf.getvalue(), COMMENT_IMAGE_PROFILE
        )
        with PILImage.open(BytesIO(static_result.data)) as img:
            self.assertEqual(img.info.get("icc_profile"), self.swapped_rgb_icc)

        anim_buf = BytesIO()
        frames = [
            PILImage.new("RGBA", (32, 32), (255, 0, 0, 255)),
            PILImage.new("RGBA", (32, 32), (0, 255, 0, 255)),
        ]
        frames[0].save(
            anim_buf,
            format="WEBP",
            save_all=True,
            append_images=frames[1:],
            duration=[80, 80],
            loop=0,
            icc_profile=self.rgb_icc,
        )
        anim_result = normalizer.normalize(anim_buf.getvalue(), COMMENT_IMAGE_PROFILE)
        with PILImage.open(BytesIO(anim_result.data)) as img:
            self.assertEqual(img.info.get("icc_profile"), self.rgb_icc)

        bad_buf = BytesIO()
        PILImage.new("RGB", (32, 32), (100, 150, 200)).save(
            bad_buf, format="PNG", icc_profile=self.lab_icc
        )
        bad_result = normalizer.normalize(bad_buf.getvalue(), COMMENT_IMAGE_PROFILE)
        with PILImage.open(BytesIO(bad_result.data)) as img:
            self.assertIsNone(img.info.get("icc_profile"))
