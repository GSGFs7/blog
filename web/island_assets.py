import re
from dataclasses import dataclass
from html.parser import HTMLParser

from django.conf import settings

from web.vite_manifest import ViteManifest, load_vite_manifest

ISLAND_NAME = re.compile(r"[A-Za-z][A-Za-z0-9]*")
BEHAVIOR_NAME = re.compile(r"[a-z][a-z0-9-]*")
PAGE_MODULE_HINT = re.compile(
    r"data-solid-island|data-behavior|image-placeholder", re.IGNORECASE
)
ISLAND_ATTR = re.compile(r"data-solid-island", re.IGNORECASE)
ISLAND_LOADER_PREFIX = "island-loader:"
BEHAVIOR_LOADER_PREFIX = "behavior-loader:"
BOOTSTRAP_ENTRY = "web/typescript/core/islands/bootstrap.tsx"


@dataclass(frozen=True, slots=True)
class IslandAssets:
    modules: dict[str, str]
    preloads: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PageModuleAssets:
    islands: dict[str, str]
    behaviors: dict[str, str]
    preloads: tuple[str, ...] = ()


class _PageModuleParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.islands: dict[str, None] = {}
        self.behaviors: dict[str, None] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        for attr, value in attrs:
            if not value:
                continue
            if attr == "data-solid-island" and ISLAND_NAME.fullmatch(value):
                self.islands[value] = None
            elif attr == "data-behavior":
                for token in value.split():
                    if BEHAVIOR_NAME.fullmatch(token):
                        self.behaviors[token] = None
            elif (
                tag == "img"
                and attr == "class"
                and "image-placeholder" in value.split()
            ):
                self.behaviors["image-placeholder"] = None

    @classmethod
    def extract(cls, html: str) -> tuple[list[str], list[str]]:
        if not PAGE_MODULE_HINT.search(html):
            return [], []

        parser = cls()
        parser.feed(html)
        parser.close()
        return list(parser.islands), list(parser.behaviors)


def _dev_modules(prefix: str, names: list[str]) -> dict[str, str]:
    dev_url = settings.VITE_DEV_SERVER_URL.rstrip("/")
    return {name: f"{dev_url}/{prefix}/{name}.js" for name in names}


def _prod_modules(
    manifest: ViteManifest,
    loader_prefix: str,
    names: list[str],
) -> tuple[dict[str, str], list[str]]:
    modules: dict[str, str] = {}
    loader_keys: list[str] = []
    for name in names:
        key = f"{loader_prefix}{name}"
        file_name = manifest.file(key)
        if file_name:
            modules[name] = manifest.dist_url(file_name)
            loader_keys.append(key)
    return modules, loader_keys


def _collect_preloads(
    manifest: ViteManifest,
    island_loader_keys: list[str],
    behavior_loader_keys: list[str] = (),
) -> tuple[str, ...]:
    files: dict[str, None] = {}
    if island_loader_keys:
        for file_name in manifest.static_js_files(BOOTSTRAP_ENTRY):
            files[file_name] = None
    for key in (*island_loader_keys, *behavior_loader_keys):
        for file_name in manifest.static_js_files(key):
            files[file_name] = None
        for file_name in manifest.dynamic_js_files(key):
            files[file_name] = None
    return tuple(manifest.dist_url(file_name) for file_name in files)


def island_modules(html: str) -> dict[str, str]:
    if not ISLAND_ATTR.search(html):
        return {}
    names, _ = _PageModuleParser.extract(html)
    if not names:
        return {}
    if settings.DEBUG:
        return _dev_modules("@islands", names)

    modules, _ = _prod_modules(load_vite_manifest(), ISLAND_LOADER_PREFIX, names)
    return modules


def island_registry_assets(html: str) -> IslandAssets:
    assets = page_registry_assets(html)
    return IslandAssets(assets.islands, assets.preloads)


def page_registry_assets(html: str) -> PageModuleAssets:
    island_names, behavior_names = _PageModuleParser.extract(html)
    if not island_names and not behavior_names:
        return PageModuleAssets({}, {})
    if settings.DEBUG:
        return PageModuleAssets(
            _dev_modules("@islands", island_names),
            _dev_modules("@behaviors", behavior_names),
        )

    manifest = load_vite_manifest()
    islands, island_keys = _prod_modules(manifest, ISLAND_LOADER_PREFIX, island_names)
    behaviors, behavior_keys = _prod_modules(
        manifest, BEHAVIOR_LOADER_PREFIX, behavior_names
    )
    if not islands and not behaviors:
        return PageModuleAssets({}, {})
    return PageModuleAssets(
        islands,
        behaviors,
        _collect_preloads(manifest, island_keys, behavior_keys),
    )
