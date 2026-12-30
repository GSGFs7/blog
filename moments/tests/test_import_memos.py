import hashlib
import json
from datetime import datetime
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from PIL import Image as PILImage

from api.models import Guest
from media_service.models import Image, ImageResource
from moments.models import Moment, MomentImage, PrivateImage

from .test_media import TEST_STORAGES


class ImportMemosTest(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            override_settings(
                USE_S3=False,
                STORAGES=TEST_STORAGES,
                MEDIA_ROOT=root / "media",
                PRIVATE_MEDIA_ROOT=root / "private",
            )
        )
        self.path = root / "memos.zip"
        self.author = Guest.objects.create(
            name="Admin", email="a@example.org", is_admin=True
        )
        self.time = "2026-12-01T01:02:03Z"

    def export(
        self,
        visibility="PUBLIC",
        checksum=None,
        reaction="❤️",
        state="NORMAL",
        content="前文 ![图](/file/attachments/a) 后文",
        include_attachment=True,
    ):
        buf = BytesIO()
        PILImage.new("RGB", (64, 48)).save(buf, "JPEG")
        raw = buf.getvalue()
        attachment = {
            "uid": "a",
            "filename": "图.jpg",
            "type": "image/jpeg",
            "path": "attachments/a/图.jpg",
            "size": len(raw),
            "sha256": checksum or hashlib.sha256(raw).hexdigest(),
        }
        attachments = [attachment, {"uid": "unused"}] if include_attachment else []
        row = {
            "uid": "one",
            "creator": "admin",
            "visibility": visibility,
            "state": state,
            "pinned": True,
            "createTime": self.time,
            "updateTime": self.time,
            "contentPath": "memos/one.md",
            "attachments": attachments,
            "comments": [{"id": 1}],
            "tags": ["测试"],
            "reactions": [
                {"creator": "admin", "reactionType": reaction, "createTime": self.time}
            ],
        }
        with ZipFile(self.path, "w") as z:
            z.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "format": "memos-export",
                        "formatVersion": "1.0",
                        "scope": {"kind": "USER", "user": {"username": "admin"}},
                        "counts": {"memos": 1, "attachments": len(attachments)},
                    }
                ),
            )
            z.writestr("memos/one.json", json.dumps(row))
            z.writestr(row["contentPath"], content)
            if include_attachment:
                z.writestr(attachment["path"], raw)

    def invoke(self, *args):
        output = StringIO()
        call_command(
            "import_memos",
            str(self.path),
            *args,
            stdout=output,
            stderr=output,
        )
        return output.getvalue()

    def test_dry_run_and_idempotent_import(self):
        self.export()
        self.assertIn("new=1", self.invoke("--dry-run"))
        self.assertFalse(Moment.objects.exists())
        self.assertFalse(Image.objects.exists())

        self.invoke()
        self.assertIn("skipped 1", self.invoke())

        memo = Moment.objects.get()
        link = MomentImage.objects.get()
        self.assertTrue(memo.is_public and link.is_inline)
        self.assertEqual(memo.published_at, datetime.fromisoformat(self.time))
        self.assertEqual(memo.updated_at, memo.published_at)
        self.assertEqual(memo.author, self.author)
        self.assertEqual(Image.objects.count(), 1)
        resource = link.public_image.resource
        self.assertEqual(memo.content, f"前文 ![图]({resource.file.url}) 后文")
        self.assertIn("<img", memo.content_html)

    def test_conflicting_visibility_or_archive_state_blocks_import(self):
        self.export("PUBLIC", state="NORMAL")
        self.invoke()

        self.export("PRIVATE", state="NORMAL")
        with self.assertRaisesMessage(CommandError, "conflicting"):
            self.invoke()

        self.export("PUBLIC", state="ARCHIVED")
        with self.assertRaisesMessage(CommandError, "conflicting"):
            self.invoke()

    def test_archived_public_memo_uses_public_image_bucket(self):
        self.export("PUBLIC", state="ARCHIVED")
        output = self.invoke("--dry-run")
        self.assertIn("images=1 public=1 private=0", output)

        self.invoke()
        memo = Moment.objects.get()
        link = MomentImage.objects.get()
        self.assertEqual(memo.visibility, Moment.Visibility.PUBLIC)
        self.assertTrue(memo.is_archived)
        self.assertFalse(memo.is_public)
        self.assertIsNotNone(link.public_image)
        self.assertIsNone(link.private_image)
        self.assertFalse(PrivateImage.objects.exists())

    def test_restricted_images_use_private_proxy(self):
        self.export("PROTECTED")
        self.invoke()
        memo = Moment.objects.get()
        self.assertEqual(memo.visibility, "private")
        self.assertIn(PrivateImage.objects.get().proxy_url, memo.content_html)
        self.assertFalse(Image.objects.exists())

    def test_invalid_checksum_aborts(self):
        self.export(checksum="bad")
        with self.assertRaisesMessage(CommandError, "SHA-256"):
            self.invoke()
        self.assertFalse(Moment.objects.exists())

    def test_empty_memo_aborts(self):
        self.export(content="   \n", include_attachment=False)
        with self.assertRaisesMessage(CommandError, "Empty memo"):
            self.invoke()
        self.assertFalse(Moment.objects.exists())

    @override_settings(MAX_FRAME_PIXELS=1024)
    def test_resize_oversized_jpeg(self):
        self.export()
        self.invoke()
        self.assertEqual(ImageResource.objects.get().width, 32)

    def test_ignores_stickers_and_other_metadata(self):
        self.export(reaction="sticker:old")
        self.invoke()
        memo = Moment.objects.get()
        self.assertFalse(memo.guest_reactions.exists())
        self.assertFalse(memo.tags.exists())
        self.assertEqual(memo.images.count(), 1)

    def test_ambiguous_author_requires_selection(self):
        self.export()
        Guest.objects.create(name="Second", email="b@example.org", is_admin=True)
        with self.assertRaisesMessage(CommandError, "--author"):
            self.invoke()
        self.invoke("--author", str(self.author.pk))
        self.assertEqual(Moment.objects.get().author, self.author)

    def test_external_image_before_inline_attachment_on_same_line(self):
        self.export(
            content="![ext](https://example.com/e.jpg) ![图](/file/attachments/a)"
        )
        self.invoke()
        memo = Moment.objects.get()
        resource = MomentImage.objects.get().public_image.resource
        self.assertEqual(
            memo.content,
            f"![ext](https://example.com/e.jpg) ![图]({resource.file.url})",
        )

    def test_malformed_attachments_field_raises_command_error(self):
        self.export(content="纯文字", include_attachment=False)
        with ZipFile(self.path, "a") as z:
            row = json.loads(z.read("memos/one.json"))
        row["attachments"] = None
        with ZipFile(self.path, "w") as z:
            z.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "format": "memos-export",
                        "formatVersion": "1.0",
                        "scope": {"kind": "USER", "user": {"username": "admin"}},
                        "counts": {"memos": 1, "attachments": 0},
                    }
                ),
            )
            z.writestr("memos/one.json", json.dumps(row))
            z.writestr("memos/one.md", "纯文字")
        self.invoke()
        self.assertEqual(Moment.objects.get().content, "纯文字")

        row["attachments"] = [{"uid": ["bad"]}]
        with ZipFile(self.path, "w") as z:
            z.writestr(
                "manifest.json",
                json.dumps(
                    {
                        "format": "memos-export",
                        "formatVersion": "1.0",
                        "scope": {"kind": "USER", "user": {"username": "admin"}},
                        "counts": {"memos": 1, "attachments": 1},
                    }
                ),
            )
            z.writestr("memos/one.json", json.dumps(row))
            z.writestr("memos/one.md", "纯文字")
        with self.assertRaisesMessage(CommandError, "Attachment uid must be a string"):
            self.invoke()

    def test_reused_unprocessed_resource_schedules_post_commit_refresh(self):
        self.export()
        self.invoke()
        Moment.objects.all().delete()
        resource = ImageResource.objects.get()
        self.assertFalse(resource.is_processed)

        with (
            patch(
                "moments.management.commands._memos.refresh_moment_html"
            ) as refresh_html,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.invoke()

        memo = Moment.objects.get()
        refresh_html.assert_called_once()
        self.assertEqual(refresh_html.call_args.args[0], memo.pk)
