import base64
import shutil
import tempfile
from io import BytesIO
from unittest.mock import patch

from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from PIL import Image as PILImage
from PIL import ImageCms, ImageFilter

from media_service.constants import (
    AVIF_IMAGE_QUALITY,
    AVIF_THUMBNAIL_QUALITY,
    PLACEHOLDER_IMAGE_QUALITY,
    WEBP_IMAGE_QUALITY,
)
from media_service.models import ImageResource
from media_service.tasks import (
    process_image,
    process_responsive_variants,
    save_optimized_image,
)


@override_settings(SECURE_SSL_REDIRECT=False)
class MediaTasksTest(TestCase):
    def setUp(self):
        self.media_root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media_root, ignore_errors=True)
        self.override = override_settings(MEDIA_ROOT=self.media_root)
        self.override.enable()
        self.addCleanup(self.override.disable)

    @staticmethod
    def build_image_resource_content():
        buffer = BytesIO()
        image = PILImage.new("RGB", (100, 100), "blue")
        image.save(buffer, format="PNG")
        content = buffer.getvalue()
        return ContentFile(content, name="task-test.png"), len(content)

    def test_process_image_marks_resource_as_processed(self):
        file, size = self.build_image_resource_content()
        image_resource = ImageResource.objects.create(
            checksum="b" * 64,
            file=file,
            width=100,
            height=100,
            size=size,
            mime_type="image/png",
        )

        process_image(image_resource.id)
        image_resource.refresh_from_db()

        self.assertTrue(image_resource.is_processed)
        self.assertFalse(image_resource.variants.exists())

    def test_process_image_blurs_placeholder(self):
        file, size = self.build_image_resource_content()
        image_resource = ImageResource.objects.create(
            checksum="e" * 64,
            file=file,
            width=100,
            height=100,
            size=size,
            mime_type="image/png",
        )

        with patch(
            "media_service.tasks.ImageFilter.GaussianBlur",
            wraps=ImageFilter.GaussianBlur,
        ) as blur:
            process_image(image_resource.id)

        blur.assert_called_once_with(radius=2)
        image_resource.refresh_from_db()
        self.assertTrue(image_resource.placeholder)

    @override_settings(MAX_FRAME_PIXELS=9_999)
    def test_tasks_reject_oversized_resource_before_encoding(self):
        file, size = self.build_image_resource_content()
        resource = ImageResource.objects.create(
            checksum="f" * 64,
            file=file,
            width=100,
            height=100,
            size=size,
            mime_type="image/png",
            responsive_variants_enabled=True,
        )

        for task in (process_image, process_responsive_variants):
            with (
                self.subTest(task=task.name),
                patch("media_service.tasks.save_optimized_image") as encode,
                self.assertLogs("media_service.tasks", level="WARNING") as logs,
            ):
                task(resource.pk)
                encode.assert_not_called()
                self.assertIn("Rejected image resource", logs.output[0])

        resource.refresh_from_db()
        self.assertFalse(resource.is_processed)
        self.assertFalse(resource.avif_file)
        self.assertFalse(resource.webp_file)
        self.assertFalse(resource.thumbnail)
        self.assertFalse(resource.placeholder)
        self.assertFalse(resource.variants.exists())

    def test_failed_encoding_does_not_mark_complete_or_reschedule(self):
        file, size = self.build_image_resource_content()
        resource = ImageResource.objects.create(
            checksum="g" * 64,
            file=file,
            width=100,
            height=100,
            size=size,
            mime_type="image/png",
        )

        with (
            patch("media_service.tasks.save_optimized_image", side_effect=OSError),
            patch("media_service.signals.process_image.delay") as enqueue,
            self.captureOnCommitCallbacks(execute=True),
            self.assertLogs("media_service.tasks", level="WARNING"),
        ):
            process_image(resource.pk)

        enqueue.assert_not_called()
        resource.refresh_from_db()
        self.assertFalse(resource.is_processed)
        self.assertFalse(resource.avif_file)
        self.assertFalse(resource.webp_file)

    def test_animated_images_keep_frames_and_timing(self):
        for source_format, default_image in (
            ("GIF", False),
            ("WEBP", False),
            ("PNG", False),
            ("AVIF", False),
            ("PNG", True),
        ):
            with self.subTest(source_format=source_format, default_image=default_image):
                buffer = BytesIO()
                frames = [
                    PILImage.new("RGB", (100, 60), color)
                    for color in ("red", "green", "blue")
                ]
                if default_image:
                    frames.insert(0, PILImage.new("RGB", (100, 60), "darkred"))
                frames[0].save(
                    buffer,
                    format=source_format,
                    save_all=True,
                    append_images=frames[1:],
                    duration=[100, 200, 300],
                    loop=2,
                    default_image=default_image,
                )
                resource = ImageResource.objects.create(
                    checksum=f"{source_format.lower()}{int(default_image)}".ljust(
                        64, "a"
                    ),
                    file=ContentFile(buffer.getvalue(), name=f"test.{source_format}"),
                    width=100,
                    height=60,
                    size=buffer.tell(),
                    mime_type=PILImage.MIME[source_format],
                    responsive_variants_enabled=True,
                )

                process_image(resource.pk)
                resource.refresh_from_db()
                with patch("media_service.tasks.RESPONSIVE_IMAGE_WIDTHS", (50, 100)):
                    process_responsive_variants(resource.pk)

                outputs = [(resource.avif_file, 100), (resource.webp_file, 100)]
                outputs.extend(
                    (variant.file, variant.width) for variant in resource.variants.all()
                )
                self.assertEqual(len(outputs), 6)
                for file, width in outputs:
                    with file.open("rb") as data, PILImage.open(data) as result:
                        self.assertEqual(result.n_frames, 3)
                        self.assertEqual(result.size, (width, round(width * 0.6)))
                        if result.format == "WEBP" and source_format != "AVIF":
                            self.assertEqual(result.info["loop"], 2)
                        for index, duration in enumerate((100, 200, 300)):
                            result.seek(index)
                            result.load()
                            self.assertAlmostEqual(
                                result.info["duration"], duration, delta=1
                            )
                            pixel = result.convert("RGB").getpixel((0, 0))
                            self.assertEqual(pixel.index(max(pixel)), index)

                with (
                    resource.thumbnail.open("rb") as data,
                    PILImage.open(data) as thumbnail,
                ):
                    self.assertEqual(getattr(thumbnail, "n_frames", 1), 1)
                    pixel = thumbnail.convert("RGB").getpixel((0, 0))
                    self.assertEqual(pixel.index(max(pixel)), 0)
                placeholder = BytesIO(
                    base64.b64decode(resource.placeholder.split(",", 1)[1])
                )
                with PILImage.open(placeholder) as result:
                    self.assertEqual(getattr(result, "n_frames", 1), 1)

    def test_responsive_variants_are_only_generated_when_enabled(self):
        file, size = self.build_image_resource_content()
        image_resource = ImageResource.objects.create(
            checksum="c" * 64,
            file=file,
            width=100,
            height=100,
            size=size,
            mime_type="image/png",
        )

        process_responsive_variants(image_resource.id)
        self.assertFalse(image_resource.variants.exists())

        image_resource.responsive_variants_enabled = True
        image_resource.save(update_fields=["responsive_variants_enabled"])
        process_responsive_variants(image_resource.id)

        self.assertEqual(
            set(image_resource.variants.values_list("format", "width")),
            {("avif", 100), ("webp", 100)},
        )

    def test_processing_does_not_overwrite_responsive_variant_setting(self):
        file, size = self.build_image_resource_content()
        image_resource = ImageResource.objects.create(
            checksum="d" * 64,
            file=file,
            width=100,
            height=100,
            size=size,
            mime_type="image/png",
        )
        stale_resource = ImageResource.objects.get(pk=image_resource.pk)
        ImageResource.objects.filter(pk=image_resource.pk).update(
            responsive_variants_enabled=True
        )

        with patch(
            "media_service.tasks.ImageResource.objects.get",
            return_value=stale_resource,
        ):
            process_image(image_resource.id, force=True)

        image_resource.refresh_from_db()
        self.assertTrue(image_resource.responsive_variants_enabled)

    def test_encoding_uses_configured_quality_settings(self):
        file, size = self.build_image_resource_content()
        resource = ImageResource.objects.create(
            checksum="h" * 64,
            file=file,
            width=100,
            height=100,
            size=size,
            mime_type="image/png",
            responsive_variants_enabled=True,
        )

        saved_calls = []
        original_save = PILImage.Image.save

        def record_save(image_self, fp, format=None, **params):
            saved_calls.append((format, params.get("quality")))
            return original_save(image_self, fp, format=format, **params)

        with (
            patch(
                "media_service.tasks.save_optimized_image",
                wraps=save_optimized_image,
            ) as encode,
            patch.object(PILImage.Image, "save", record_save),
        ):
            process_image(resource.pk)
            process_responsive_variants(resource.pk)

        self.assertEqual(
            [(call.args[2], call.args[3]) for call in encode.call_args_list],
            [
                ("AVIF", AVIF_IMAGE_QUALITY),
                ("WEBP", WEBP_IMAGE_QUALITY),
                ("AVIF", AVIF_IMAGE_QUALITY),
                ("WEBP", WEBP_IMAGE_QUALITY),
            ],
        )
        self.assertEqual(
            saved_calls,
            [
                ("AVIF", AVIF_IMAGE_QUALITY),
                ("WEBP", WEBP_IMAGE_QUALITY),
                ("AVIF", AVIF_THUMBNAIL_QUALITY),
                ("WEBP", PLACEHOLDER_IMAGE_QUALITY),
                ("AVIF", AVIF_IMAGE_QUALITY),
                ("WEBP", WEBP_IMAGE_QUALITY),
            ],
        )

    @staticmethod
    def build_swapped_rgb_icc() -> bytes:
        srgb_bytes = bytearray(
            ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        )
        r_idx = srgb_bytes.index(b"rXYZ")
        g_idx = srgb_bytes.index(b"gXYZ")
        srgb_bytes[r_idx : r_idx + 4] = b"gXYZ"
        srgb_bytes[g_idx : g_idx + 4] = b"rXYZ"
        return bytes(srgb_bytes)

    def test_preserves_rgb_icc_and_converts_placeholder_to_srgb(self):
        icc_bytes = self.build_swapped_rgb_icc()
        buffer = BytesIO()
        PILImage.new("RGB", (100, 100), (220, 40, 20)).save(
            buffer, format="PNG", icc_profile=icc_bytes
        )
        content = buffer.getvalue()
        resource = ImageResource.objects.create(
            checksum="i" * 64,
            file=ContentFile(content, name="wide-gamut.png"),
            width=100,
            height=100,
            size=len(content),
            mime_type="image/png",
            responsive_variants_enabled=True,
        )

        process_image(resource.pk)
        with patch("media_service.tasks.RESPONSIVE_IMAGE_WIDTHS", (50, 100)):
            process_responsive_variants(resource.pk)

        resource.refresh_from_db()
        outputs = [resource.avif_file, resource.webp_file, resource.thumbnail]
        outputs.extend(variant.file for variant in resource.variants.all())
        self.assertEqual(len(outputs), 7)

        for output_file in outputs:
            with output_file.open("rb") as data, PILImage.open(data) as result:
                self.assertEqual(result.info.get("icc_profile"), icc_bytes)

        placeholder_bytes = base64.b64decode(resource.placeholder.split(",", 1)[1])
        with PILImage.open(BytesIO(placeholder_bytes)) as placeholder:
            self.assertIsNone(placeholder.info.get("icc_profile"))
            r, g, b = placeholder.convert("RGB").getpixel((16, 16))
            self.assertGreater(g, r)
            self.assertGreater(g, b)

    def test_animated_and_non_rgb_icc_handling(self):
        rgb_icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        lab_icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("LAB")).tobytes()

        anim_src = BytesIO()
        frames = [
            PILImage.new("RGBA", (40, 40), (255, 0, 0, 255)),
            PILImage.new("RGBA", (40, 40), (0, 0, 255, 255)),
        ]
        frames[0].save(
            anim_src,
            format="WEBP",
            save_all=True,
            append_images=frames[1:],
            duration=[100, 100],
            loop=0,
            icc_profile=rgb_icc,
        )
        anim_src.seek(0)

        with PILImage.open(anim_src) as opened:
            for image_format in ("AVIF", "WEBP"):
                out = BytesIO()
                save_optimized_image(opened, out, image_format, 60, (20, 20))
                out.seek(0)
                with PILImage.open(out) as result:
                    self.assertEqual(result.info.get("icc_profile"), rgb_icc)

        for bad_icc in (lab_icc, b"not-a-valid-icc"):
            source = PILImage.new("RGB", (32, 32), (100, 150, 200))
            source.info["icc_profile"] = bad_icc
            for image_format in ("AVIF", "WEBP"):
                out = BytesIO()
                save_optimized_image(source, out, image_format, 60)
                out.seek(0)
                with PILImage.open(out) as result:
                    self.assertIsNone(result.info.get("icc_profile"))

    def test_thumbnail_converts_oversized_icc_to_srgb(self):
        icc_bytes = self.build_swapped_rgb_icc()
        buffer = BytesIO()
        PILImage.new("RGB", (100, 100), (220, 40, 20)).save(
            buffer, format="PNG", icc_profile=icc_bytes
        )
        content = buffer.getvalue()
        resource = ImageResource.objects.create(
            checksum="j" * 64,
            file=ContentFile(content, name="large-icc.png"),
            width=100,
            height=100,
            size=len(content),
            mime_type="image/png",
        )

        with patch("media_service.tasks.THUMBNAIL_MAX_ICC_BYTES", 100):
            process_image(resource.pk)

        resource.refresh_from_db()
        with resource.thumbnail.open("rb") as data, PILImage.open(data) as thumb:
            self.assertIsNone(thumb.info.get("icc_profile"))
            r, g, b = thumb.convert("RGB").getpixel((50, 50))
            self.assertGreater(g, r)
            self.assertGreater(g, b)

    def test_rgb_transparency_key_preserved_in_placeholder_and_srgb_thumbnail(self):
        icc_bytes = self.build_swapped_rgb_icc()
        buffer = BytesIO()
        src = PILImage.new("RGB", (64, 64), (220, 40, 20))
        for y in range(64):
            for x in range(32, 64):
                src.putpixel((x, y), (10, 20, 200))
        src.save(
            buffer,
            format="PNG",
            transparency=(220, 40, 20),
            icc_profile=icc_bytes,
        )
        content = buffer.getvalue()
        resource = ImageResource.objects.create(
            checksum="k" * 64,
            file=ContentFile(content, name="trns-rgb.png"),
            width=64,
            height=64,
            size=len(content),
            mime_type="image/png",
        )

        with patch("media_service.tasks.THUMBNAIL_MAX_ICC_BYTES", 100):
            process_image(resource.pk)

        resource.refresh_from_db()
        with resource.thumbnail.open("rb") as data, PILImage.open(data) as thumb:
            rgba_thumb = thumb.convert("RGBA")
            self.assertEqual(rgba_thumb.getpixel((4, 32))[3], 0)
            self.assertEqual(rgba_thumb.getpixel((60, 32))[3], 255)

        placeholder_bytes = base64.b64decode(resource.placeholder.split(",", 1)[1])
        with PILImage.open(BytesIO(placeholder_bytes)) as placeholder:
            rgba_placeholder = placeholder.convert("RGBA")
            self.assertEqual(rgba_placeholder.getpixel((0, 16))[3], 0)
            self.assertEqual(rgba_placeholder.getpixel((31, 16))[3], 255)

    def test_palette_checkerboard_placeholder_preserves_both_colors(self):
        image = PILImage.new("P", (64, 64))
        image.putpalette([255, 0, 0, 0, 255, 0] + [0] * 762)
        for y in range(64):
            for x in range(64):
                image.putpixel((x, y), (x + y) % 2)
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        content = buffer.getvalue()
        resource = ImageResource.objects.create(
            checksum="l" * 64,
            file=ContentFile(content, name="checkerboard.png"),
            width=64,
            height=64,
            size=len(content),
            mime_type="image/png",
        )

        process_image(resource.pk)
        resource.refresh_from_db()

        placeholder_bytes = base64.b64decode(resource.placeholder.split(",", 1)[1])
        with PILImage.open(BytesIO(placeholder_bytes)) as placeholder:
            r, g, b = placeholder.convert("RGB").getpixel((16, 16))
            self.assertGreater(r, 80)
            self.assertGreater(g, 80)
            self.assertLess(b, 40)

    def test_save_optimized_image_resizes_rgb_without_copy(self):
        source = PILImage.new("RGB", (64, 64), (10, 120, 220))
        buffer = BytesIO()
        with patch.object(PILImage.Image, "copy") as copy_mock:
            save_optimized_image(source, buffer, "WEBP", WEBP_IMAGE_QUALITY, (32, 32))
        copy_mock.assert_not_called()
        buffer.seek(0)
        with PILImage.open(buffer) as result:
            self.assertEqual(result.size, (32, 32))
