from django.core.management.base import BaseCommand, CommandError

from api.markdown import CommentMarkdown, CommentRenderError, CommentTooComplexError
from api.models import Comment


class Command(BaseCommand):
    help = "Rebuild sanitized comment HTML for stored Markdown comments."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview matching comments without updating the database.",
        )
        parser.add_argument(
            "--only-version",
            type=int,
            default=None,
            help="Only rebuild comments with this exact render_version.",
        )
        parser.add_argument(
            "--max-version",
            type=int,
            default=None,
            help="Only rebuild comments with render_version <= this value.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Rebuild all comments regardless of current render_version.",
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=200,
            help="Number of comments to fetch per batch (default: 200).",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Maximum number of comments to process (0 means unlimited).",
        )

    def handle(self, *args, **options):
        dry_run: bool = options["dry_run"]
        only_version: int | None = options["only_version"]
        max_version: int | None = options["max_version"]
        force: bool = options["force"]
        batch_size: int = options["batch_size"]
        limit: int = options["limit"]

        selected_modes = sum([only_version is not None, max_version is not None, force])
        if selected_modes > 1:
            raise CommandError(
                "--only-version, --max-version, and --force are mutually exclusive"
            )
        if only_version is not None and only_version < 0:
            raise CommandError("--only-version must be non-negative")
        if max_version is not None and max_version < 0:
            raise CommandError("--max-version must be non-negative")
        if batch_size < 1:
            raise CommandError("--batch-size must be at least 1")
        if limit < 0:
            raise CommandError("--limit must be non-negative")

        queryset = Comment.objects.only("id", "content", "render_version", "updated_at")
        if only_version is not None:
            queryset = queryset.filter(render_version=only_version)
        elif max_version is not None:
            queryset = queryset.filter(render_version__lte=max_version)
        elif not force:
            queryset = queryset.filter(render_version__lt=CommentMarkdown.VERSION)

        processed = 0
        rebuilt = 0
        skipped = 0
        failed = 0
        last_pk = 0

        while True:
            remaining = limit - processed if limit > 0 else batch_size
            if limit > 0 and remaining <= 0:
                break
            take = min(batch_size, remaining) if limit > 0 else batch_size
            batch = list(queryset.filter(pk__gt=last_pk).order_by("pk")[:take])
            if not batch:
                break

            for comment in batch:
                last_pk = comment.pk
                processed += 1

                expected_content = comment.content
                expected_version = comment.render_version
                expected_updated_at = comment.updated_at

                if dry_run:
                    self.stdout.write(
                        f"[dry-run] comment={comment.pk} "
                        f"version={expected_version} -> {CommentMarkdown.VERSION}"
                    )
                    rebuilt += 1
                    continue

                try:
                    comment_html = CommentMarkdown.render(expected_content)
                except (CommentRenderError, CommentTooComplexError) as exc:
                    failed += 1
                    self.stderr.write(
                        self.style.WARNING(f"Failed comment={comment.pk}: {exc}")
                    )
                    continue

                updated = Comment.objects.filter(
                    pk=comment.pk,
                    content=expected_content,
                    render_version=expected_version,
                    updated_at=expected_updated_at,
                ).update(
                    content_html=comment_html,
                    render_version=CommentMarkdown.VERSION,
                )
                if not updated:
                    skipped += 1
                    continue

                rebuilt += 1

        self.stdout.write(
            f"Done. rebuilt={rebuilt}, skipped={skipped}, failed={failed}"
        )
