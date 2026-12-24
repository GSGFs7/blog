from collections.abc import Sequence
from typing import TYPE_CHECKING

from asgiref.sync import sync_to_async
from django.conf import settings
from django.utils.html import escape
from markdown_it_rs_py import CommentRenderPlan, MarkdownIt

if TYPE_CHECKING:
    from api.models import Comment


class CommentRenderError(RuntimeError):
    pass


class CommentTooComplexError(ValueError):
    pass


class CommentMarkdown:
    VERSION = 1
    MIN_TRUSTED_VERSION = 1

    @classmethod
    def _min_trusted_version(cls) -> int:
        configured = getattr(
            settings, "MIN_TRUSTED_COMMENT_RENDER_VERSION", cls.MIN_TRUSTED_VERSION
        )
        return max(int(configured), cls.MIN_TRUSTED_VERSION)

    @staticmethod
    def _site_origins() -> tuple[str, ...]:
        origins: list[str] = []
        for attr in ("CSRF_TRUSTED_ORIGINS", "COMMENT_SITE_ORIGINS"):
            for raw in getattr(settings, attr, ()):
                if isinstance(raw, str):
                    cleaned = raw.strip()
                    if cleaned and "*" not in cleaned:
                        origins.append(cleaned)
        return tuple(dict.fromkeys(origins))

    @classmethod
    def prepare(
        cls, content: str, *, site_origins: Sequence[str] | None = None
    ) -> CommentRenderPlan:
        origins = cls._site_origins() if site_origins is None else tuple(site_origins)
        return MarkdownIt.prepare_comment(content, site_origins=origins)

    @classmethod
    def render(cls, content: str, *, site_origins: Sequence[str] | None = None) -> str:
        try:
            plan = cls.prepare(content, site_origins=site_origins)
            return plan.finish() if plan.has_content else ""
        except ValueError as exc:
            raise CommentTooComplexError(str(exc)) from exc
        except Exception as exc:
            raise CommentRenderError("comment markdown rendering failed") from exc

    @classmethod
    async def arender(
        cls, content: str, *, site_origins: Sequence[str] | None = None
    ) -> str:
        return await sync_to_async(cls.render, thread_sensitive=False)(
            content, site_origins=site_origins
        )

    @classmethod
    def apply(cls, comment: Comment, html: str) -> str:
        comment.content_html = html
        comment.render_version = cls.VERSION
        return html

    @classmethod
    def render_and_apply(
        cls, comment: Comment, *, site_origins: Sequence[str] | None = None
    ) -> str:
        html = cls.render(comment.content, site_origins=site_origins)
        return cls.apply(comment, html)

    @classmethod
    async def arender_and_apply(
        cls, comment: Comment, *, site_origins: Sequence[str] | None = None
    ) -> str:
        html = await cls.arender(comment.content, site_origins=site_origins)
        return cls.apply(comment, html)

    @classmethod
    def resolve_html(cls, comment: Comment) -> str:
        if comment.status == comment.Status.DELETED:
            return ""
        if comment.render_version >= cls._min_trusted_version():
            return comment.content_html
        return escape(comment.content)
