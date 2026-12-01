import re
from dataclasses import dataclass
from html.parser import HTMLParser

from django.conf import settings

from web.vite_manifest import ViteManifest, load_vite_manifest

ISLAND_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]*")
ISLAND_ATTR = re.compile(r"data-solid-island", re.IGNORECASE)
ISLAND_LOADER_PREFIX = "island-loader:"
BOOTSTRAP_ENTRY = "web/typescript/core/bootstrap.tsx"


@dataclass(frozen=True, slots=True)
class IslandAssets:
    modules: dict[str, str]
    preloads: tuple[str, ...] = ()


class _IslandNameParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.names: dict[str, None] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        for attr, value in attrs:
            if attr == "data-solid-island" and value and ISLAND_NAME.fullmatch(value):
                self.names[value] = None

    @classmethod
    def extract(cls, html: str) -> list[str]:
        if not ISLAND_ATTR.search(html):
            return []

        parser = cls()
        parser.feed(html)
        parser.close()
        return list(parser.names)


def _dev_modules(names: list[str]) -> dict[str, str]:
    dev_url = settings.VITE_DEV_SERVER_URL.rstrip("/")
    return {name: f"{dev_url}/@islands/{name}.js" for name in names}


def _prod_modules(
    manifest: ViteManifest, names: list[str]
) -> tuple[dict[str, str], list[str]]:
    modules: dict[str, str] = {}
    loader_keys: list[str] = []
    for name in names:
        key = f"{ISLAND_LOADER_PREFIX}{name}"
        file_name = manifest.file(key)
        if file_name:
            modules[name] = manifest.dist_url(file_name)
            loader_keys.append(key)
    return modules, loader_keys


def _collect_preloads(
    manifest: ViteManifest, loader_keys: list[str]
) -> tuple[str, ...]:
    files: dict[str, None] = {}
    for file_name in manifest.static_js_files(BOOTSTRAP_ENTRY):
        files[file_name] = None
    for key in loader_keys:
        for file_name in manifest.static_js_files(key):
            files[file_name] = None
        for file_name in manifest.dynamic_js_files(key):
            files[file_name] = None
    return tuple(manifest.dist_url(file_name) for file_name in files)


def island_modules(html: str) -> dict[str, str]:
    names = _IslandNameParser.extract(html)
    if not names:
        return {}
    if settings.DEBUG:
        return _dev_modules(names)

    modules, _ = _prod_modules(load_vite_manifest(), names)
    return modules


def island_registry_assets(html: str) -> IslandAssets:
    names = _IslandNameParser.extract(html)
    if not names:
        return IslandAssets({})
    if settings.DEBUG:
        return IslandAssets(_dev_modules(names))

    manifest = load_vite_manifest()
    modules, loader_keys = _prod_modules(manifest, names)
    if not modules:
        return IslandAssets({})
    return IslandAssets(modules, _collect_preloads(manifest, loader_keys))
