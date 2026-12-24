from collections.abc import Sequence
from typing import Any, Mapping, TypedDict

class _OptionalImageMetadata(TypedDict, total=False):
    avif_src: str | None
    webp_src: str | None
    width: int | None
    height: int | None
    placeholder: str | None

class ImageMetadata(_OptionalImageMetadata):
    src: str

class RenderPlan:
    @property
    def image_checksums(self) -> tuple[str, ...]: ...
    @property
    def toc(self) -> list[dict[str, Any]]: ...
    @property
    def frontmatter(self) -> dict[str, Any] | None: ...
    def finish(
        self,
        images: Mapping[str, ImageMetadata] | None = None,
        *,
        music_placeholder: str | None = None,
    ) -> str: ...

class CommentLink:
    @property
    def url(self) -> str: ...
    @property
    def is_external(self) -> bool: ...

class CommentImage:
    @property
    def url(self) -> str: ...
    @property
    def alt(self) -> str: ...

class CommentRenderPlan:
    @property
    def has_content(self) -> bool: ...
    @property
    def plain_text(self) -> str: ...
    @property
    def prose_text(self) -> str: ...
    @property
    def code_text(self) -> str: ...
    @property
    def links(self) -> tuple[CommentLink, ...]: ...
    @property
    def images(self) -> tuple[CommentImage, ...]: ...
    def finish(self, images: Mapping[str, ImageMetadata] | None = None) -> str: ...

class MarkdownIt:
    def __init__(self) -> None: ...
    def strip_markdown(self, src: str) -> str: ...
    @staticmethod
    def prepare_comment(
        src: str,
        *,
        site_origins: Sequence[str] = (),
    ) -> CommentRenderPlan: ...
    def prepare(
        self,
        src: str,
        *,
        include_toc: bool = False,
        include_frontmatter: bool = False,
        image_picture_source_prefixes: Sequence[str] = (),
    ) -> RenderPlan: ...
