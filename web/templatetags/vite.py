from django import template
from django.conf import settings
from django.utils.html import format_html_join
from django.utils.safestring import mark_safe

from web.vite_manifest import load_vite_manifest

register = template.Library()


@register.simple_tag
def vite_asset(entry_point: str):
    if settings.DEBUG:
        return f"{settings.VITE_DEV_SERVER_URL.rstrip('/')}/{entry_point}"
    return load_vite_manifest().asset_url(entry_point)


@register.simple_tag
def vite_modulepreload(entry_point: str):
    if settings.DEBUG:
        return ""

    manifest = load_vite_manifest()
    files = manifest.static_js_files(entry_point, include_self=False, strict=True)
    return format_html_join(
        "\n",
        '<link rel="modulepreload" href="{}" crossorigin>',
        ((manifest.dist_url(file),) for file in files),
    )


@register.simple_tag
def vite_hmr():
    if settings.DEBUG:
        return mark_safe(
            f'<script type="module" src="{settings.VITE_DEV_SERVER_URL.rstrip("/")}'
            '/@vite/client"></script>'
        )
    return ""
