import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from django.conf import settings


class ViteManifestError(RuntimeError):
    pass


@lru_cache(maxsize=4)
def _read_manifest(path: Path) -> dict[str, Any]:
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ViteManifestError(
            "Vite manifest not found. Run `pnpm run build` first."
        ) from exc
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ViteManifestError("Vite manifest.json is invalid JSON.") from exc
    except OSError as exc:
        raise ViteManifestError("Vite manifest.json could not be read.") from exc

    if not isinstance(entries, dict):
        raise ViteManifestError("Vite manifest.json must contain a JSON object.")
    return entries


class ViteManifest:
    def __init__(self, entries: dict[str, Any]):
        self._entries = entries

    def _entry(self, key: str) -> dict[str, Any] | None:
        entry = self._entries.get(key)
        return entry if isinstance(entry, dict) else None

    def file(self, key: str) -> str | None:
        entry = self._entry(key)
        if not entry:
            return None

        file_name = entry.get("file")
        return file_name if isinstance(file_name, str) else None

    def require_file(self, key: str) -> str:
        file_name = self.file(key)
        if file_name is None:
            raise RuntimeError(f"Vite asset `{key}` is missing from manifest.json.")
        return file_name

    @staticmethod
    def dist_url(file_name: str) -> str:
        return f"{settings.STATIC_URL}dist/{file_name}"

    def asset_url(self, key: str) -> str:
        return self.dist_url(self.require_file(key))

    def static_js_files(
        self,
        key: str,
        *,
        include_self: bool = True,
        strict: bool = False,
    ) -> list[str]:
        seen: set[str] = set()
        files: dict[str, None] = {}
        self._collect_static_js(
            key,
            seen,
            files,
            include_self=include_self,
            strict=strict,
        )
        return list(files)

    def dynamic_js_files(self, key: str) -> list[str]:
        entry = self._entry(key)
        if not entry:
            return []

        files: dict[str, None] = {}
        for dynamic_key in entry.get("dynamicImports", ()):
            file_name = self.file(dynamic_key)
            if file_name and file_name.endswith(".js"):
                files[file_name] = None
        return list(files)

    def _collect_static_js(
        self,
        key: str,
        seen: set[str],
        files: dict[str, None],
        *,
        include_self: bool,
        strict: bool,
    ) -> None:
        if key in seen:
            return

        seen.add(key)
        entry = self._entry(key)
        if entry is None:
            if strict:
                raise RuntimeError(f"Vite asset `{key}` is missing from manifest.json.")
            return

        if include_self:
            file_name = self.file(key)
            if file_name is None:
                if strict:
                    raise RuntimeError(
                        f"Vite asset `{key}` is missing from manifest.json."
                    )
            elif file_name.endswith(".js"):
                files[file_name] = None

        for dependency in entry.get("imports", ()):
            self._collect_static_js(
                dependency,
                seen,
                files,
                include_self=True,
                strict=strict,
            )


def load_vite_manifest() -> "ViteManifest":
    path = Path(settings.STATIC_ROOT) / "dist" / "manifest.json"
    return ViteManifest(_read_manifest(path))


def clear_vite_manifest_cache() -> None:
    _read_manifest.cache_clear()
