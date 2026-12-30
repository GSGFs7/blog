import shutil
import tempfile
from pathlib import Path

from django.core.checks import run_checks
from django.test import SimpleTestCase, override_settings


class PrivateMediaChecksTest(SimpleTestCase):
    def setUp(self):
        super().setUp()
        self.base_dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base_dir, ignore_errors=True)

    def test_local_private_root_inside_media_root_fails_check(self):
        media_root = self.base_dir / "media"
        private_root = media_root / "private"
        with override_settings(
            USE_S3=False,
            MEDIA_ROOT=media_root,
            PRIVATE_MEDIA_ROOT=private_root,
        ):
            errors = [check for check in run_checks() if check.id == "moments.E002"]
            self.assertEqual(len(errors), 1)

    def test_local_separate_private_root_passes_check(self):
        media_root = self.base_dir / "media"
        private_root = self.base_dir / "private_media"
        with override_settings(
            USE_S3=False,
            MEDIA_ROOT=media_root,
            PRIVATE_MEDIA_ROOT=private_root,
        ):
            errors = [
                check
                for check in run_checks()
                if check.id in {"moments.E001", "moments.E002"}
            ]
            self.assertEqual(errors, [])

    def test_s3_private_bucket_collision_fails_check(self):
        with override_settings(
            USE_S3=True,
            S3_BUCKET_NAME="shared-bucket",
            S3_PRIVATE_BUCKET_NAME="shared-bucket",
        ):
            errors = [check for check in run_checks() if check.id == "moments.E001"]
            self.assertEqual(len(errors), 1)

    def test_s3_distinct_private_bucket_passes_check(self):
        with override_settings(
            USE_S3=True,
            S3_BUCKET_NAME="public-bucket",
            S3_PRIVATE_BUCKET_NAME="private-bucket",
        ):
            errors = [check for check in run_checks() if check.id == "moments.E001"]
            self.assertEqual(errors, [])
