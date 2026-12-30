from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.forms import inlineformset_factory
from django.test import RequestFactory, TestCase

from api.models import Guest
from media_service.models import Image, ImageResource
from moments.admin import (
    MomentAdminForm,
    MomentImageInlineFormSet,
    StickerAdmin,
)
from moments.models import (
    Moment,
    MomentImage,
    MomentReaction,
    PrivateImage,
    Sticker,
)


class MomentAdminTest(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.site = AdminSite()
        user_model = get_user_model()
        self.superuser = user_model.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="password",
        )
        self.author = Guest.objects.create(
            name="Author",
            email="author@example.com",
            is_admin=True,
        )
        self.resource = ImageResource.objects.create(
            checksum="c" * 64,
            file=f"images/raw/cc/cc/{'c' * 64}.png",
            width=100,
            height=100,
            size=1024,
            mime_type="image/png",
        )
        self.public_image = Image.objects.create(
            resource=self.resource,
            original_name="pub.png",
            uploader=self.author,
        )
        self.private_image = PrivateImage.objects.create(
            checksum="d" * 64,
            storage_key=f"private/images/dd/dd/{'d' * 64}.png",
            original_name="priv.png",
            uploader=self.author,
            width=100,
            height=100,
            size=1024,
            mime_type="image/png",
        )
        self.inline_formset_cls = inlineformset_factory(
            Moment,
            MomentImage,
            formset=MomentImageInlineFormSet,
            fields=(
                "position",
                "public_image",
                "private_image",
                "is_inline",
                "alt_text",
            ),
            extra=1,
        )

    def test_moment_formset_rejects_empty_moment(self):
        moment = Moment(author=self.author, content="   ")
        formset = self.inline_formset_cls(
            data={
                "images-TOTAL_FORMS": "0",
                "images-INITIAL_FORMS": "0",
                "images-MIN_NUM_FORMS": "0",
                "images-MAX_NUM_FORMS": "1000",
            },
            instance=moment,
            prefix="images",
        )
        self.assertFalse(formset.is_valid())

    def test_moment_formset_enforces_visibility_match(self):
        private_moment = Moment.objects.create(
            author=self.author,
            content="secret",
            visibility=Moment.Visibility.PRIVATE,
        )
        formset = self.inline_formset_cls(
            data={
                "images-TOTAL_FORMS": "1",
                "images-INITIAL_FORMS": "0",
                "images-MIN_NUM_FORMS": "0",
                "images-MAX_NUM_FORMS": "1000",
                "images-0-position": "0",
                "images-0-public_image": str(self.public_image.pk),
                "images-0-private_image": "",
                "images-0-alt_text": "",
            },
            instance=private_moment,
            prefix="images",
        )
        self.assertFalse(formset.is_valid())

        public_moment = Moment.objects.create(
            author=self.author,
            content="open",
            visibility=Moment.Visibility.PUBLIC,
        )
        formset_pub = self.inline_formset_cls(
            data={
                "images-TOTAL_FORMS": "1",
                "images-INITIAL_FORMS": "0",
                "images-MIN_NUM_FORMS": "0",
                "images-MAX_NUM_FORMS": "1000",
                "images-0-position": "0",
                "images-0-public_image": "",
                "images-0-private_image": str(self.private_image.pk),
                "images-0-alt_text": "",
            },
            instance=public_moment,
            prefix="images",
        )
        self.assertFalse(formset_pub.is_valid())

    def test_moment_admin_form_blocks_visibility_change_with_images(self):
        moment = Moment.objects.create(
            author=self.author,
            content="has image",
            visibility=Moment.Visibility.PRIVATE,
        )
        MomentImage.objects.create(
            moment=moment,
            position=0,
            private_image=self.private_image,
        )
        form = MomentAdminForm(
            data={
                "author": str(self.author.pk),
                "content": "has image",
                "visibility": Moment.Visibility.PUBLIC,
                "published_at": moment.published_at.isoformat(),
            },
            instance=moment,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("visibility", form.errors)

    def test_sticker_admin_protects_slug_and_referenced_deletion(self):
        sticker = Sticker.objects.create(
            slug="mugyu",
            name="むぎゅ",
            image=self.public_image,
        )
        moment = Moment.objects.create(
            author=self.author,
            content="hi",
            visibility=Moment.Visibility.PUBLIC,
        )
        MomentReaction.objects.create(
            moment=moment,
            reaction_key=sticker.reaction_key,
            count=3,
        )

        sticker_admin = StickerAdmin(Sticker, self.site)
        request = self.factory.post("/not-admin/moments/sticker/")
        request.user = self.superuser
        request.session = {}
        request._messages = FallbackStorage(request)

        self.assertNotIn("slug", sticker_admin.get_readonly_fields(request, obj=None))
        self.assertIn("slug", sticker_admin.get_readonly_fields(request, obj=sticker))
        self.assertFalse(sticker_admin.has_delete_permission(request, obj=sticker))

        sticker_admin.delete_queryset(request, Sticker.objects.filter(pk=sticker.pk))
        self.assertTrue(Sticker.objects.filter(pk=sticker.pk).exists())
