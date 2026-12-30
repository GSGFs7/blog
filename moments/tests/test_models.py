from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings

from api.models import Guest
from media_service.models import Image, ImageResource
from moments.models import (
    Moment,
    MomentGuestReaction,
    MomentImage,
    MomentReaction,
    PrivateImage,
    Sticker,
)


class MomentModelsTest(TestCase):
    def setUp(self):
        self.admin_guest = Guest.objects.create(
            name="Admin",
            email="admin@example.com",
            is_admin=True,
        )
        self.visitor_guest = Guest.objects.create(
            name="Visitor",
            email="visitor@example.com",
            is_admin=False,
        )
        self.moment = Moment.objects.create(
            author=self.admin_guest,
            content="Hello moments",
        )
        self.resource = ImageResource.objects.create(
            checksum="a" * 64,
            file=f"images/raw/aa/aa/{'a' * 64}.png",
            width=100,
            height=100,
            size=1024,
            mime_type="image/png",
        )
        self.public_image = Image.objects.create(
            resource=self.resource,
            original_name="pub.png",
            uploader=self.admin_guest,
        )
        self.private_image = PrivateImage.objects.create(
            checksum="b" * 64,
            storage_key=f"private/images/bb/bb/{'b' * 64}.png",
            original_name="priv.png",
            uploader=self.admin_guest,
            width=100,
            height=100,
            size=2048,
            mime_type="image/png",
        )

    def test_moment_defaults_to_private_and_unarchived(self):
        self.assertEqual(self.moment.visibility, Moment.Visibility.PRIVATE)
        self.assertFalse(self.moment.is_pinned)
        self.assertFalse(self.moment.is_archived)
        self.assertFalse(self.moment.is_public)

    def test_moment_image_requires_exactly_one_target(self):
        both_empty = MomentImage(moment=self.moment, position=0)
        with self.assertRaises(ValidationError):
            both_empty.clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            both_empty.save()

        both_set = MomentImage(
            moment=self.moment,
            position=1,
            public_image=self.public_image,
            private_image=self.private_image,
        )
        with self.assertRaises(ValidationError):
            both_set.clean()
        with self.assertRaises(IntegrityError), transaction.atomic():
            both_set.save()

    def test_moment_image_position_unique_per_moment(self):
        MomentImage.objects.create(
            moment=self.moment,
            position=0,
            private_image=self.private_image,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            MomentImage.objects.create(
                moment=self.moment,
                position=0,
                public_image=self.public_image,
            )

    def test_reaction_and_sticker_constraints(self):
        sticker = Sticker.objects.create(
            slug="mugyu",
            name="むぎゅ",
            image=self.public_image,
        )
        self.assertEqual(sticker.reaction_key, "sticker:mugyu")

        MomentReaction.objects.create(
            moment=self.moment,
            reaction_key=sticker.reaction_key,
            count=2,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            MomentReaction.objects.create(
                moment=self.moment,
                reaction_key=sticker.reaction_key,
                count=1,
            )

        MomentGuestReaction.objects.create(
            moment=self.moment,
            guest=self.visitor_guest,
            reaction_key="❤️",
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            MomentGuestReaction.objects.create(
                moment=self.moment,
                guest=self.visitor_guest,
                reaction_key="❤️",
            )

    @override_settings(
        IMAGE_PICTURE_URL_PREFIXES={
            "/media/images/raw/": {
                "avif": "/media/images/avif/",
                "webp": "/media/images/webp/",
            }
        }
    )
    def test_processed_image_signal_refreshes_inline_moment_html(self):
        moment = Moment.objects.create(
            author=self.admin_guest,
            visibility=Moment.Visibility.PUBLIC,
            content=f"![pub]({self.resource.file.url})",
            content_html="",
        )
        MomentImage.objects.create(
            moment=moment,
            position=0,
            is_inline=True,
            public_image=self.public_image,
        )

        avif_path = f"images/avif/aa/aa/{'a' * 64}.avif"
        placeholder = "data:image/webp;base64,AAAA"

        with (
            patch("media_service.signals.process_image.delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.resource.avif_file = avif_path
            self.resource.save(update_fields=["avif_file", "is_processed"])
        moment.refresh_from_db()
        self.assertIn("<picture>", moment.content_html)
        self.assertIn(f"/media/{avif_path}", moment.content_html)
        delay.assert_not_called()

        Moment.objects.filter(pk=moment.pk).update(content_html="")
        with (
            patch("media_service.signals.process_image.delay") as delay,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.resource.placeholder = placeholder
            self.resource.save(update_fields=["placeholder"])
        moment.refresh_from_db()
        self.assertIn(placeholder, moment.content_html)
        delay.assert_called_once_with(self.resource.pk)
