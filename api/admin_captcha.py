from django import forms
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.helpers import Fieldset
from django.core.exceptions import PermissionDenied
from django.core.validators import DomainNameValidator
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from api.models import Captcha


class CaptchaForm(forms.ModelForm):
    class Meta:
        model = Captcha
        fields = (
            "allow_comments",
            "mode",
            "allow_anonymous",
            "anonymous_mode",
            "anonymous_require_review",
            "turnstile_site_key",
            "turnstile_secret",
            "turnstile_hostnames",
        )
        labels = {"turnstile_site_key": "Turnstile site key"}
        widgets = {
            "turnstile_secret": forms.PasswordInput(
                attrs={"autocomplete": "new-password"}
            ),
        }
        help_texts = {
            "turnstile_hostnames": "Comma-separated hostnames only.",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.turnstile_secret:
            self.fields[
                "turnstile_secret"
            ].help_text = "Leave blank to keep the current secret."

    def clean_turnstile_hostnames(self) -> str:
        hostnames = [
            item.strip().lower()
            for item in self.cleaned_data["turnstile_hostnames"].split(",")
            if item.strip()
        ]
        validate = DomainNameValidator(accept_idna=False)
        for hostname in hostnames:
            if settings.DEBUG and hostname in {"localhost", "127.0.0.1"}:
                continue
            validate(hostname)
        return ",".join(dict.fromkeys(hostnames))

    def clean(self):
        cleaned = super().clean()
        uses_turnstile = Captcha.Mode.TURNSTILE in {
            cleaned.get("mode"),
            cleaned.get("anonymous_mode"),
        }
        if uses_turnstile:
            for field in ("turnstile_site_key", "turnstile_hostnames"):
                if field in cleaned and not cleaned[field]:
                    self.add_error(
                        field, "Required when Cloudflare Turnstile is enabled."
                    )
            if (
                not cleaned.get("turnstile_secret")
                and not self.instance.turnstile_secret
            ):
                self.add_error(
                    "turnstile_secret", "Required when Cloudflare Turnstile is enabled."
                )
        return cleaned


@sensitive_post_parameters("turnstile_secret")
@require_http_methods(["GET", "POST"])
def captcha_view(request: HttpRequest) -> HttpResponse:
    if not request.user.is_superuser:
        raise PermissionDenied

    current = Captcha.objects.filter(pk=1).first()
    form = CaptchaForm(
        request.POST if request.method == "POST" else None,
        instance=current,
    )
    if request.method == "POST" and form.is_valid():
        updates = form.cleaned_data.copy()
        if not updates["turnstile_secret"]:
            updates.pop("turnstile_secret")
        Captcha.objects.update_or_create(pk=1, defaults=updates)
        messages.success(request, "Captcha settings saved.")
        return redirect("admin:captcha")

    return TemplateResponse(
        request,
        "admin/api/captcha.html",
        {
            **admin.site.each_context(request),
            "title": "Captcha",
            "form": form,
            "fieldset": Fieldset(form, fields=CaptchaForm.Meta.fields),
        },
    )
