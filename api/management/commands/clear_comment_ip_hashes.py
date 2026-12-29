from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from api.models import Comment, CommentBlock


class Command(BaseCommand):
    help = "Clear stored Comment.ip_hash values and delete CommentBlock rows."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview how many comments and blocks would be affected.",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Clear stored Comment.ip_hash values and delete CommentBlock rows.",
        )
        parser.add_argument(
            "--before",
            type=str,
            default=None,
            help=(
                "Only clear comments and blocks created before this timezone-aware "
                "ISO-8601 timestamp (e.g. 2026-12-29T15:00:00+08:00)."
            ),
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=1000,
            help="Number of comments to clear per batch (default: 1000).",
        )

    @staticmethod
    def _parse_before(raw: str | None) -> datetime | None:
        if raw is None:
            return None
        dt = parse_datetime(raw)
        if dt is None or not timezone.is_aware(dt):
            raise CommandError(
                "--before must be a valid timezone-aware ISO-8601 datetime"
            )
        return dt

    def handle(self, *args, **options):
        dry_run: bool = options["dry_run"]
        force: bool = options["force"]
        before = self._parse_before(options["before"])
        batch_size: int = options["batch_size"]

        if dry_run == force:
            raise CommandError("Specify exactly one of --dry-run or --force")
        if batch_size < 1:
            raise CommandError("--batch-size must be at least 1")

        comment_qs = Comment.objects.exclude(ip_hash="")
        block_qs = CommentBlock.objects.all()
        if before is not None:
            comment_qs = comment_qs.filter(created_at__lt=before)
            block_qs = block_qs.filter(created_at__lt=before)

        if dry_run:
            comment_count = comment_qs.count()
            block_count = block_qs.count()
            self.stdout.write(
                f"[dry-run] Would clear {comment_count} comment ip_hash(es) "
                f"and delete {block_count} comment block(s)."
            )
            return

        cleared_comments = 0
        last_pk = 0
        while True:
            pks = list(
                comment_qs.filter(pk__gt=last_pk)
                .order_by("pk")
                .values_list("pk", flat=True)[:batch_size]
            )
            if not pks:
                break
            last_pk = pks[-1]
            cleared_comments += Comment.objects.filter(pk__in=pks).update(ip_hash="")

        with transaction.atomic():
            block_hashes = list(
                block_qs.order_by().values_list("ip_hash", flat=True).distinct()
            )
            deleted_blocks, _ = block_qs.delete()
            CommentBlock.invalidate_cache_on_commit(block_hashes)

        self.stdout.write(
            self.style.SUCCESS(
                f"Cleared {cleared_comments} comment ip_hash(es) "
                f"and deleted {deleted_blocks} comment block(s)."
            )
        )
