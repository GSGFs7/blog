import json
from functools import lru_cache
from pathlib import Path

from django import template
from django.conf import settings
from django.utils.html import format_html, format_html_join
from django.utils.safestring import SafeString, mark_safe

from web.island_assets import page_registry_assets

register = template.Library()


@lru_cache(maxsize=1)
def _load_manifest(path: Path):
    return json.loads(path.read_text())


@lru_cache(maxsize=1)
def _manifest_path() -> Path:
    return Path(settings.BASE_DIR / "web/static/ssr/solid-islands.json")


@lru_cache(maxsize=2)
def _get_solid_wrapper(dev: bool) -> str:
    if dev:
        return '<div data-solid-island="{}" data-props="{}">{}</div>'
    return '<div data-solid-island="{}" data-solid-ssr data-props="{}">{}</div>'


@register.simple_tag
def solid_island(name: str, **props):
    islands = (
        _load_manifest(_manifest_path())["islands"]
        # in dev mode, we don't need placeholder
        if settings.SOLID_ISLANDS_SSR
        else {}
    )
    if name not in islands:
        tmplt = _get_solid_wrapper(dev=True)
        return format_html(tmplt, name, json.dumps(props, separators=(",", ":")), "")

    tmplt = _get_solid_wrapper(dev=False)
    item = islands[name]
    merged_props = {**item.get("props", {}), **props}
    html = item["html"]
    return format_html(
        tmplt,
        name,
        json.dumps(merged_props, separators=(",", ":")),
        mark_safe(html),
    )


@register.simple_block_tag
def island_registry(content: SafeString):
    assets = page_registry_assets(content)
    if not assets.islands and not assets.behaviors:
        return content

    parts: list[SafeString] = [content]
    if assets.preloads:
        parts.append(
            format_html_join(
                "",
                '<link rel="modulepreload" href="{}" crossorigin>',
                ((url,) for url in assets.preloads),
            )
        )
    if assets.islands:
        parts.append(
            format_html(
                '<template id="app-island-registry" data-modules="{}"></template>',
                json.dumps(assets.islands, separators=(",", ":")),
            )
        )
    if assets.behaviors:
        parts.append(
            format_html(
                '<template id="app-behavior-registry" data-modules="{}"></template>',
                json.dumps(assets.behaviors, separators=(",", ":")),
            )
        )
    return mark_safe("".join(parts))
