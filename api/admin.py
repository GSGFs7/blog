import logging
from typing import Any

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.template.defaultfilters import pluralize
from django.utils import timezone

from api.constants import POST_RESERVED_SLUGS
from api.models import (
    Anime,
    ApiClient,
    ApiClientCredential,
    Comment,
    CommentBlock,
    Gal,
    Guest,
    OAuthIdentity,
    OAuthProvider,
    Post,
    Tag,
)
from api.utils import chinese_slugify, extract_metadata, normalize_slug
from api.widgets import MarkdownEditorWidget

logger = logging.getLogger(__name__)


class PostAdminForm(forms.ModelForm):
    class Meta:
        model = Post
        fields = "__all__"
        widgets = {"content": MarkdownEditorWidget}

    def clean(self):
        """
        Cleans and validates form data for a Post model.

        - Extracts metadata from the 'content' field using front matter if available.
        - If 'title' is missing, attempts to extract it from metadata;
         checks for uniqueness.
        - Automatically generates 'slug' from metadata or the title if not provided.
        - Collects validation errors for missing or duplicate fields and raises
         ValidationError if any are found.

        Returns:
            dict: The cleaned and possibly modified form data.

        Raises:
            ValidationError: If required fields are missing, cannot be
            extracted/generated, or if the title is not unique.
        """

        cleaned_data = super().clean()
        title: str | None = cleaned_data.get("title")
        content: str | None = cleaned_data.get("content")

        metadata = {}
        errors = {}

        # === content ===
        if content:
            metadata = extract_metadata(content)
        else:
            errors["content"] = "Content field cannot be empty."

        # === tags ===
        if not cleaned_data.get("tags"):
            tag_names: str | None = metadata.get("tags")
            if tag_names:
                tags_to_set = []
                for tag_name in tag_names:
                    tag_obj, _ = Tag.objects.get_or_create(name=tag_name)
                    tags_to_set.append(tag_obj)
                cleaned_data["tags"] = tags_to_set

        # === title ===
        if not title:
            extracted_title = metadata.get("title")
            if extracted_title:
                cleaned_data["title"] = extracted_title
                if (
                    Post.objects.filter(title=extracted_title)
                    .exclude(pk=self.instance.pk)
                    .exists()
                ):
                    errors["title"] = (
                        "The title extracted from Front Matter already exists."
                    )
            else:
                errors["title"] = (
                    "The title field cannot be empty and cannot be "
                    "automatically extracted from Front Matter."
                )

        # === slug ===
        slug = cleaned_data.get("slug") or metadata.get("slug")
        if not slug:
            slug = chinese_slugify(str(cleaned_data.get("title", "")))
        slug = normalize_slug(str(slug))
        cleaned_data["slug"] = slug
        if not slug:
            errors["slug"] = (
                "Slug field cannot be empty and cannot be automatically generated."
            )
        elif Post.objects.filter(slug=slug).exclude(pk=self.instance.pk).exists():
            errors["slug"] = "The slug already exists."
        if slug in POST_RESERVED_SLUGS or slug.isdigit():
            errors["slug"] = (
                "Slug is reserved or purely numeric. Please choose another."
            )

        if errors:
            raise ValidationError(errors)

        return cleaned_data


class PostAdmin(admin.ModelAdmin):
    form = PostAdminForm
    readonly_fields = ["updated_at", "content_update_at"]
    list_display = [
        "title",
        "status",
        "published_at",
        "created_at",
        "updated_at",
    ]  # 在列表中显示日期
    list_filter = ["status", "category"]  # 添加过滤器
    search_fields = ["title", "content"]  # 添加搜索功能
    fieldsets = [
        (
            None,
            {
                "fields": [
                    "title",
                    "content",
                    "layout",
                    "tags",
                    "category",
                    "status",
                ]
            },
        ),
        (
            "Meta data",
            {
                "fields": [
                    "cover_image",
                    "header_image",
                    "slug",
                    "meta_description",
                    "view_count",
                    "order",
                    "keywords",
                    "content_update_at",
                    "published_at",
                ]
            },
        ),
    ]

    def get_queryset(self, request):
        return super().get_queryset(request).defer("content_html")

    @admin.action(
        permissions=["change"],
        description="Re-render Markdown for selected posts (HTML and TOC only)",
    )
    def rerender_markdown(self, request, queryset):
        from api.tasks import rerender_post_markdown_task

        self._queue_post_tasks(
            request, queryset, rerender_post_markdown_task, "Markdown rendering"
        )

    @admin.action(
        permissions=["change"],
        description="Regenerate all derived content for selected posts",
    )
    def regenerate_content(self, request, queryset):
        from api.tasks import regenerate_post_content_task

        self._queue_post_tasks(
            request, queryset, regenerate_post_content_task, "content regeneration"
        )

    @admin.action(
        permissions=["change"],
        description="Regenerate only the embeddings for selected posts",
    )
    def regenerate_embeddings(self, request, queryset):
        from api.tasks import generate_post_chunks_embedding_task

        self._queue_post_tasks(
            request,
            queryset,
            generate_post_chunks_embedding_task,
            "embedding generation",
        )

    def _queue_post_tasks(self, request, queryset, task, description):
        queued = failed = 0
        for post_id in queryset.values_list("pk", flat=True).iterator():
            try:
                task.delay(post_id)
            except Exception:
                logger.exception(
                    "Failed to queue %s task for post %s", description, post_id
                )
                failed += 1
            else:
                queued += 1

        message = f"Queued {description} for {queued} post{pluralize(queued)}."
        if failed:
            self.message_user(
                request,
                f"{message} Failed to queue {failed} task{pluralize(failed)}.",
                messages.WARNING,
            )
        else:
            self.message_user(request, message)

    @admin.action(description="Publish selected posts")
    @transaction.atomic
    def make_published(self, request, queryset):
        drafts = queryset.exclude(status="published")
        incomplete = drafts.filter(
            Q(content_html__isnull=True)
            | Q(toc__isnull=True)
            | Q(tokenized_content__isnull=True)
        )
        for post in incomplete.select_for_update():
            post.save(update_fields=["content"])
        updated = drafts.update(status="published", published_at=timezone.now())
        self.message_user(request, f"Published {updated} post{pluralize(updated)}.")

    @admin.action(description="Move selected posts to drafts")
    def make_draft(self, request, queryset):
        updated = queryset.update(status="draft", published_at=None)
        self.message_user(
            request, f"Moved {updated} post{pluralize(updated)} to drafts."
        )

    actions = [
        rerender_markdown,
        regenerate_content,
        regenerate_embeddings,
        make_published,
        make_draft,
    ]


class AnonymousCommentFilter(admin.SimpleListFilter):
    title = "author type"
    parameter_name = "is_anonymous"

    def lookups(self, request, model_admin):
        return [
            ("yes", "Anonymous"),
            ("no", "OAuth"),
        ]

    def queryset(self, request, queryset):
        if self.value() == "yes":
            return queryset.filter(guest__isnull=True)
        if self.value() == "no":
            return queryset.filter(guest__isnull=False)
        return queryset


class CommentAdmin(admin.ModelAdmin):
    fieldsets = [
        (
            None,
            {
                "fields": [
                    "post",
                    "root",
                    "reply_to",
                    "guest",
                    "author_name",
                    "content",
                ]
            },
        ),
        (
            "Moderation",
            {
                "fields": [
                    "status",
                    "moderation_reason",
                    "ip_hash",
                ]
            },
        ),
        (
            "Rendering",
            {
                "fields": [
                    "render_version",
                    "content_html",
                ]
            },
        ),
        (
            "Client Information",
            {
                "fields": [
                    "user_agent",
                    "OS",
                    "platform",
                    "browser",
                    "browser_version",
                ]
            },
        ),
        (
            "Time Information",
            {
                "fields": [
                    "created_at",
                    "updated_at",
                ]
            },
        ),
    ]

    readonly_fields = [
        "post",
        "root",
        "reply_to",
        "guest",
        "author_name",
        "content",
        "ip_hash",
        "render_version",
        "content_html",
        "user_agent",
        "OS",
        "platform",
        "browser",
        "browser_version",
        "created_at",
        "updated_at",
    ]
    list_select_related = ["post", "guest"]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        if not change:
            raise PermissionDenied("Comments cannot be created from admin.")
        obj.save(update_fields=["status", "moderation_reason", "updated_at"])

    def delete_model(self, request, obj):
        raise PermissionDenied("Comments cannot be permanently deleted from admin.")

    def delete_queryset(self, request, queryset):
        raise PermissionDenied("Comments cannot be permanently deleted from admin.")

    list_display = [
        "author_display",
        "is_anonymous_display",
        "status",
        "moderation_reason",
        "post",
        "content_preview",
        "created_at",
    ]
    list_filter = ["status", AnonymousCommentFilter]
    search_fields = [
        "content",
        "author_name",
        "guest__name",
        "moderation_reason",
        "ip_hash",
    ]
    actions = [
        "approve_comments",
        "mark_as_spam",
        "mark_as_deleted",
        "mark_spam_and_block_ip",
    ]

    @admin.display(description="Author")
    def author_display(self, obj: Comment) -> str:
        if obj.guest_id is not None:
            return obj.guest.name
        return obj.author_name or "(Anonymous)"

    @admin.display(boolean=True, description="Anonymous")
    def is_anonymous_display(self, obj: Comment) -> bool:
        return obj.is_anonymous

    @admin.display(description="Content")
    def content_preview(self, obj: Comment) -> str:
        return obj.content[:40]

    @admin.action(permissions=["change"], description="Approve selected comments")
    def approve_comments(self, request, queryset):
        updated = queryset.update(status=Comment.Status.PUBLISHED)
        self.message_user(request, f"Approved {updated} comment(s).")

    @admin.action(permissions=["change"], description="Mark selected comments as spam")
    def mark_as_spam(self, request, queryset):
        updated = queryset.update(status=Comment.Status.SPAM)
        self.message_user(request, f"Marked {updated} comment(s) as spam.")

    @admin.action(
        permissions=["change"], description="Mark selected comments as deleted"
    )
    def mark_as_deleted(self, request, queryset):
        updated = queryset.update(status=Comment.Status.DELETED)
        self.message_user(request, f"Marked {updated} comment(s) as deleted.")

    def has_block_ip_permission(self, request):
        block_admin = self.admin_site.get_model_admin(CommentBlock)
        return (
            self.has_change_permission(request)
            and block_admin.has_add_permission(request)
            and block_admin.has_change_permission(request)
        )

    @admin.action(
        permissions=["block_ip"],
        description="Mark as spam and block anonymous IP hash",
    )
    def mark_spam_and_block_ip(self, request, queryset):
        reason = "Blocked from comment moderation"
        now = timezone.now()
        with transaction.atomic():
            ip_hashes = list(
                queryset.filter(guest__isnull=True)
                .exclude(ip_hash="")
                .order_by()
                .values_list("ip_hash", flat=True)
                .distinct()
            )
            updated = queryset.update(status=Comment.Status.SPAM)
            if ip_hashes:
                CommentBlock.objects.bulk_create(
                    [
                        CommentBlock(ip_hash=ip_hash, reason=reason)
                        for ip_hash in ip_hashes
                    ],
                    ignore_conflicts=True,
                )
                CommentBlock.objects.filter(
                    ip_hash__in=ip_hashes,
                    expires_at__lte=now,
                ).update(expires_at=None, reason=reason)
                CommentBlock.invalidate_cache_on_commit(ip_hashes)
        self.message_user(
            request,
            (
                f"Marked {updated} comment(s) as spam and blocked "
                f"{len(ip_hashes)} IP hash(es)."
            ),
        )


class CommentBlockAdmin(admin.ModelAdmin):
    list_display = [
        "ip_hash",
        "reason",
        "expires_at",
        "is_active_display",
        "created_at",
        "updated_at",
    ]
    search_fields = ["ip_hash", "reason"]
    readonly_fields = ["created_at", "updated_at"]

    @admin.display(boolean=True, description="Active")
    def is_active_display(self, obj: CommentBlock) -> bool:
        return obj.expires_at is None or obj.expires_at > timezone.now()

    def save_model(self, request, obj, form, change):
        ip_hashes = {obj.ip_hash}
        if change and obj.pk is not None:
            previous = (
                CommentBlock.objects.filter(pk=obj.pk)
                .values_list("ip_hash", flat=True)
                .first()
            )
            if previous:
                ip_hashes.add(previous)
        super().save_model(request, obj, form, change)
        CommentBlock.invalidate_cache_on_commit(ip_hashes)

    def delete_model(self, request, obj):
        ip_hash = obj.ip_hash
        super().delete_model(request, obj)
        CommentBlock.invalidate_cache_on_commit([ip_hash])

    def delete_queryset(self, request, queryset):
        ip_hashes = list(queryset.values_list("ip_hash", flat=True))
        super().delete_queryset(request, queryset)
        CommentBlock.invalidate_cache_on_commit(ip_hashes)


class GalAdmin(admin.ModelAdmin):
    fieldsets = [
        (
            None,
            {
                "fields": [
                    "vndb_id",
                    "title",
                    "title_cn",
                    # score
                    "character_score",
                    "story_score",
                    "comprehensive_score",
                    "vndb_rating",
                    # review
                    "summary",
                    "review",
                    "review_html",
                    "cover_image",
                ]
            },
        ),
        (
            "Time Information",
            {
                "fields": [
                    "created_at",
                    "updated_at",
                ]
            },
        ),
    ]

    readonly_fields = ["created_at", "updated_at"]
    list_display = ["vndb_id", "title", "created_at", "updated_at"]


class GuestAdmin(admin.ModelAdmin):
    fieldsets = [
        (
            None,
            {
                "fields": [
                    "name",
                    "email",
                    "avatar",
                    "avatar_source_url",
                    "is_admin",
                ]
            },
        ),
        (
            "Time Information",
            {
                "fields": [
                    "created_at",
                    "updated_at",
                    "last_visit",
                ]
            },
        ),
    ]

    readonly_fields = [
        "name",
        "email",
        "avatar",
        "avatar_source_url",
        "created_at",
        "updated_at",
        "last_visit",
    ]
    list_display = ["name", "is_admin", "created_at", "updated_at"]
    list_filter = ["is_admin"]
    search_fields = ["name", "email"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return bool(
            request.user.is_superuser and super().has_change_permission(request, obj)
        )

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser and "is_admin" not in fields:
            fields.append("is_admin")
        return fields

    def save_model(self, request, obj, form, change):
        if not change or not request.user.is_superuser:
            raise PermissionDenied("Only superusers can update guest admin status.")
        obj.save(update_fields=["is_admin", "updated_at"])

    def delete_model(self, request, obj):
        raise PermissionDenied("Guests cannot be deleted from admin.")

    def delete_queryset(self, request, queryset):
        raise PermissionDenied("Guests cannot be deleted from admin.")


class AnimeAdmin(admin.ModelAdmin):
    fieldsets = [
        (
            None,
            {
                "fields": [
                    "mal_id",
                    "name",
                    "name_cn",
                    "year",
                    "synopsis",
                    "cover_image",
                    "rating",
                    "score",
                    "review",
                ]
            },
        ),
        (
            "Time Information",
            {
                "fields": [
                    "created_at",
                    "updated_at",
                ]
            },
        ),
    ]

    readonly_fields = ["created_at", "updated_at"]
    list_display = ["name", "created_at", "updated_at"]


class ApiClientCredentialInlineForm(forms.ModelForm):
    revoke = forms.BooleanField(required=False, label="Revoke")

    class Meta:
        model = ApiClientCredential
        fields = ["description", "expires_at"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and self.instance.revoked_at is not None:
            self.fields["revoke"].initial = True
            self.fields["revoke"].disabled = True

    def has_changed(self):
        return super().has_changed() or (self.is_bound and self.instance.pk is None)


class ApiClientCredentialInline(admin.TabularInline):
    model = ApiClientCredential
    form = ApiClientCredentialInlineForm
    fields = ["description", "expires_at", "revoked_at", "revoke", "created_at"]
    readonly_fields = ["revoked_at", "created_at"]
    extra = 0
    can_delete = False


class ApiClientAdmin(admin.ModelAdmin):
    list_display = [
        "client_id",
        "display_is_active",
        "expires_at",
        "revoked_at",
        "created_at",
    ]
    list_filter = []
    search_fields = ["client_id"]
    readonly_fields = [
        "created_at",
        "updated_at",
        "revoked_at",
    ]
    inlines = [ApiClientCredentialInline]

    _add_fieldsets = [
        (None, {"fields": ["client_id", "scopes"]}),
        ("Lifecycle", {"fields": ["expires_at"]}),
    ]
    _change_fieldsets = [
        (None, {"fields": ["client_id", "scopes"]}),
        ("Lifecycle", {"fields": ["expires_at", "revoked_at"]}),
        ("Timestamps", {"fields": ["created_at", "updated_at"]}),
    ]

    # makesure it display as a boolean (it will render a icon in Django Admin panel)
    @admin.display(boolean=True, description="Active")
    def display_is_active(self, obj):
        return obj.is_active

    def get_fieldsets(self, request, obj=None):
        if obj is None:
            return self._add_fieldsets
        return self._change_fieldsets

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return []
        return self.readonly_fields

    def get_inlines(self, request, obj):
        return self.inlines if obj else []

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if not change:
            raw_secret = ApiClientCredential.generate_secret()
            credential = ApiClientCredential.objects.create(
                client=obj,
                kid=ApiClientCredential.generate_kid(),
                secret=raw_secret,
            )
            self.message_user(
                request,
                f"“{obj.client_id}”的凭据 {credential.kid} secret "
                f"（只会显示一次）: {raw_secret}",
                level=messages.SUCCESS,
            )

    def save_formset(self, request, form, formset, change):
        credentials = formset.save(commit=False)
        for credential in credentials:
            inline_form = next(
                item for item in formset.forms if item.instance is credential
            )
            if credential.pk is None:
                credential.kid = ApiClientCredential.generate_kid()
                credential.secret = ApiClientCredential.generate_secret()
                credential.save()
                self.message_user(
                    request,
                    f"“{credential.client.client_id}”的凭据 {credential.kid} secret "
                    f"（只会显示一次）: {credential.secret}",
                    level=messages.SUCCESS,
                )
            else:
                if inline_form.cleaned_data.get("revoke") and not credential.revoked_at:
                    credential.revoked_at = timezone.now()
                credential.save()
        formset.save_m2m()

    actions = ["revoke_clients"]

    @admin.action(description="Revoke selected clients")
    def revoke_clients(self, request, queryset):
        now = timezone.now()
        active = queryset.filter(revoked_at__isnull=True)
        count = active.update(revoked_at=now)
        skipped = queryset.count() - count
        msg = f"Revoked {count} client{pluralize(count)}."
        if skipped:
            msg += f" Skipped {skipped} already revoked client{pluralize(skipped)}."
        self.message_user(request, msg, level=messages.SUCCESS)


class OAuthProviderAdmin(admin.ModelAdmin):
    class OAuthProviderAdminForm(forms.ModelForm):
        # redeclare it, used to enter new secret
        client_secret = forms.CharField(
            max_length=255,
            label="Client Secret",
            widget=forms.PasswordInput(render_value=False),
        )

        class Meta:
            model = OAuthProvider
            fields = "__all__"

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            if self.instance.pk:
                self.fields["client_secret"].required = False
                self.fields["client_secret"].label = "New Client Secret"
                self.fields[
                    "client_secret"
                ].help_text = "Leave blank to keep the current secret."

        def clean_client_secret(self) -> str:
            value = self.cleaned_data["client_secret"]
            if not value and self.instance.pk:
                return self.instance.client_secret
            return value

    form = OAuthProviderAdminForm
    list_display = ["provider_key", "name", "is_active", "created_at", "updated_at"]
    list_filter = ["is_active"]
    search_fields = ["provider_key", "name"]
    readonly_fields = ["created_at", "updated_at", "masked_secret"]

    fieldsets = [
        (None, {"fields": ["provider_key", "name", "is_active"]}),
        (
            "OAuth Endpoints",
            {"fields": ["authorization_url", "token_url", "userinfo_url"]},
        ),
        (
            "Credentials",
            {"fields": ["client_id", "masked_secret", "client_secret"]},
        ),
        ("Scope", {"fields": ["scope"]}),
        ("Timestamps", {"fields": ["created_at", "updated_at"]}),
    ]

    @admin.display(description="Client Secret")
    def masked_secret(self, obj):
        raw = obj.client_secret
        if not raw:
            return "-"
        return f"******{raw[-4:]}"

    def get_fieldsets(self, request, obj=None):
        fs = list(super().get_fieldsets(request, obj))
        if not obj:
            fs[2] = ("Credentials", {"fields": ["client_id", "client_secret"]})
        return fs


class OAuthIdentityAdmin(admin.ModelAdmin):
    list_display = ["guest", "provider", "user_id", "created_at", "updated_at"]
    list_filter = ["provider"]
    list_select_related = ["guest", "provider"]
    search_fields = ["guest__name", "provider__provider_key", "user_id"]
    readonly_fields = [
        "guest",
        "provider",
        "user_id",
        "masked_access_token",
        "masked_refresh_token",
        "expires_at",
        "extra_data",
        "created_at",
        "updated_at",
    ]

    fieldsets = [
        (None, {"fields": ["guest", "provider", "user_id"]}),
        (
            "Tokens",
            {"fields": ["masked_access_token", "masked_refresh_token", "expires_at"]},
        ),
        ("Extra Data", {"fields": ["extra_data"]}),
        ("Timestamps", {"fields": ["created_at", "updated_at"]}),
    ]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        raise PermissionDenied("OAuth identities are read-only in admin.")

    def delete_model(self, request, obj):
        raise PermissionDenied("OAuth identities are read-only in admin.")

    def delete_queryset(self, request, queryset):
        raise PermissionDenied("OAuth identities are read-only in admin.")

    @admin.display(description="Access Token")
    def masked_access_token(self, obj):
        if not obj.access_token:
            return "-"
        return f"******{obj.access_token[-6:]}"

    @admin.display(description="Refresh Token")
    def masked_refresh_token(self, obj):
        if not obj.refresh_token:
            return "-"
        return f"******{obj.refresh_token[-6:]}"


admin.site.register(Post, PostAdmin)
admin.site.register(Guest, GuestAdmin)
admin.site.register(Comment, CommentAdmin)
admin.site.register(CommentBlock, CommentBlockAdmin)
admin.site.register(Gal, GalAdmin)
admin.site.register(Anime, AnimeAdmin)
admin.site.register(ApiClient, ApiClientAdmin)
admin.site.register(OAuthProvider, OAuthProviderAdmin)
admin.site.register(OAuthIdentity, OAuthIdentityAdmin)
