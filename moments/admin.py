from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.forms.models import BaseInlineFormSet

from moments.models import (
    Moment,
    MomentGuestReaction,
    MomentImage,
    MomentReaction,
    PrivateImage,
    Sticker,
)


class MomentAdminForm(forms.ModelForm):
    class Meta:
        model = Moment
        fields = "__all__"

    def clean_visibility(self):
        visibility = self.cleaned_data["visibility"]
        if (
            self.instance.pk
            and visibility != self.instance.visibility
            and self.instance.images.exists()
        ):
            raise ValidationError(
                "Cannot change visibility directly in admin while images are attached."
            )
        return visibility


class MomentImageInlineFormSet(BaseInlineFormSet):
    def clean(self):
        super().clean()
        if any(self.errors):
            return

        visibility = self.instance.visibility
        active_images = 0
        for form in self.forms:
            if not form.cleaned_data or form.cleaned_data.get("DELETE"):
                continue
            active_images += 1
            public_image = form.cleaned_data.get("public_image")
            private_image = form.cleaned_data.get("private_image")
            if visibility == Moment.Visibility.PUBLIC and private_image is not None:
                raise ValidationError("Public moments can only attach public images.")
            if visibility == Moment.Visibility.PRIVATE and public_image is not None:
                raise ValidationError("Private moments can only attach private images.")

        if not self.instance.content.strip() and active_images == 0:
            raise ValidationError(
                "A moment must contain text content or at least one image."
            )


class MomentImageInline(admin.TabularInline):
    model = MomentImage
    formset = MomentImageInlineFormSet
    extra = 0
    raw_id_fields = ("public_image", "private_image")
    fields = ("position", "public_image", "private_image", "is_inline", "alt_text")


@admin.register(Moment)
class MomentAdmin(admin.ModelAdmin):
    form = MomentAdminForm
    list_display = (
        "uid",
        "author",
        "visibility",
        "is_pinned",
        "is_archived",
        "published_at",
    )
    list_filter = ("visibility", "is_pinned", "is_archived")
    search_fields = ("uid", "content")
    raw_id_fields = ("author",)
    filter_horizontal = ("tags",)
    readonly_fields = ("uid", "content_html", "created_at", "updated_at")
    inlines = (MomentImageInline,)
    ordering = ("-published_at", "-uid")


@admin.register(PrivateImage)
class PrivateImageAdmin(admin.ModelAdmin):
    list_display = (
        "uid",
        "original_name",
        "uploader",
        "mime_type",
        "width",
        "height",
        "size",
        "created_at",
    )
    search_fields = ("uid", "checksum", "original_name", "storage_key")
    raw_id_fields = ("uploader",)
    readonly_fields = (
        "uid",
        "checksum",
        "storage_key",
        "proxy_url",
        "width",
        "height",
        "size",
        "mime_type",
        "etag",
        "created_at",
        "updated_at",
    )


@admin.register(Sticker)
class StickerAdmin(admin.ModelAdmin):
    list_display = ("slug", "name", "sort_order", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("slug", "name")
    raw_id_fields = ("image",)
    readonly_fields = ("created_at", "updated_at")

    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if obj is not None and "slug" not in readonly:
            readonly.insert(0, "slug")
        return tuple(readonly)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.is_referenced():
            return False
        return super().has_delete_permission(request, obj)

    def delete_queryset(self, request, queryset):
        blocked = [sticker.slug for sticker in queryset if sticker.is_referenced()]
        if blocked:
            self.message_user(
                request,
                f"Cannot delete referenced stickers ({', '.join(blocked)}). "
                "Deactivate them with is_active=False instead.",
                level=messages.ERROR,
            )
            queryset = queryset.exclude(slug__in=blocked)
        if queryset.exists():
            super().delete_queryset(request, queryset)


@admin.register(MomentReaction)
class MomentReactionAdmin(admin.ModelAdmin):
    list_display = ("moment", "reaction_key", "count", "updated_at")
    search_fields = ("moment__uid", "reaction_key")
    raw_id_fields = ("moment",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(MomentGuestReaction)
class MomentGuestReactionAdmin(admin.ModelAdmin):
    list_display = ("moment", "guest", "reaction_key", "created_at")
    search_fields = ("moment__uid", "guest__name", "reaction_key")
    raw_id_fields = ("moment", "guest")
    readonly_fields = ("created_at",)
