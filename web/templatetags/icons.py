import re
from functools import lru_cache
from pathlib import Path

from django import template
from django.forms.utils import flatatt
from django.utils.safestring import mark_safe

register = template.Library()

ICONS_DIR = Path(__file__).resolve().parent.parent / "icons"
ICON_NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SVG_TAG_RE = re.compile(r"^\s*<svg\b([^>]*)>(.*)</svg>\s*$", re.DOTALL)
ATTR_RE = re.compile(r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*"([^"]*)"')


@lru_cache(maxsize=None)
def _load_icon(name: str) -> tuple[dict[str, str], str]:
    if not ICON_NAME_RE.fullmatch(name):
        raise ValueError(f"Invalid icon name: {name!r}")

    icon_path = ICONS_DIR / f"{name}.svg"
    if not icon_path.is_file():
        raise ValueError(f"Unknown icon: {name!r}")

    source = icon_path.read_text(encoding="utf-8")
    match = SVG_TAG_RE.match(source)
    if match is None:
        raise ValueError(f"Malformed SVG icon: {name!r}")

    attrs_str, inner_html = match.groups()
    base_attrs = dict(ATTR_RE.findall(attrs_str))
    return base_attrs, inner_html.strip()


@register.simple_tag
def icon(name: str, *, size: int | str | None = None, **kwargs):
    base_attrs, inner_html = _load_icon(name)
    attrs: dict[str, object] = dict(base_attrs)

    if size is not None:
        attrs["width"] = str(size)
        attrs["height"] = str(size)

    for key, value in kwargs.items():
        if value is None or value is False:
            continue
        attr_name = "class" if key == "class_name" else key.replace("_", "-")
        if attr_name == "class" and "class" in attrs:
            attrs["class"] = f"{attrs['class']} {value}".strip()
        else:
            attrs[attr_name] = value

    if "aria-label" in attrs:
        attrs.setdefault("role", "img")
    else:
        attrs.setdefault("aria-hidden", "true")

    return mark_safe(f"<svg{flatatt(attrs)}>{inner_html}</svg>")
