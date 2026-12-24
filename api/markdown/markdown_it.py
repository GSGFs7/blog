from collections.abc import Sequence
from typing import Any

from markdown_it_rs_py import MarkdownIt

from .comment import CommentMarkdown
from .images import _image_picture_source_prefixes, _resolve_images
from .islands import music_placeholder


class Markdown:
    md = MarkdownIt()

    def strip_markdown(self, markdown: str) -> str:
        return self.md.strip_markdown(markdown)

    def render_comment(
        self,
        markdown: str,
        *,
        site_origins: Sequence[str] | None = None,
    ) -> str:
        return CommentMarkdown.render(markdown, site_origins=site_origins)

    def render(self, markdown: str) -> str:
        """markdown -> HTML"""
        plan = self.md.prepare(
            markdown,
            image_picture_source_prefixes=_image_picture_source_prefixes(),
        )
        return plan.finish(
            _resolve_images(plan.image_checksums), music_placeholder=music_placeholder()
        )

    def render_with_toc(self, markdown: str) -> tuple[str, list[dict[str, Any]]]:
        """markdown -> (HTML, TOC)"""
        plan = self.md.prepare(
            markdown,
            include_toc=True,
            image_picture_source_prefixes=_image_picture_source_prefixes(),
        )
        html = plan.finish(
            _resolve_images(plan.image_checksums), music_placeholder=music_placeholder()
        )
        return html, plan.toc

    def render_with_frontmatter(self, markdown: str) -> tuple[dict[str, Any], str]:
        """markdown -> frontmatter + HTML"""
        plan = self.md.prepare(
            markdown,
            include_frontmatter=True,
            image_picture_source_prefixes=_image_picture_source_prefixes(),
        )
        html = plan.finish(
            _resolve_images(plan.image_checksums), music_placeholder=music_placeholder()
        )
        return plan.frontmatter or {}, html

    def extract_frontmatter(self, markdown: str) -> dict[str, Any]:
        """extract frontmatter"""
        plan = self.md.prepare(
            markdown,
            include_frontmatter=True,
            image_picture_source_prefixes=_image_picture_source_prefixes(),
        )
        return plan.frontmatter or {}
