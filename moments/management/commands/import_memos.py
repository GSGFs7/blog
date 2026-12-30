from uuid import UUID
from zipfile import BadZipFile, ZipFile

from django.core.management.base import BaseCommand, CommandError

from api.markdown import Markdown

from ._memos import MemosExportError, import_memo, plan_import, read_export


class Command(BaseCommand):
    help = (
        "Import a single user's Memos 1.0 ZIP into Moments (existing UIDs are skipped)."
    )

    def add_arguments(self, parser):
        parser.add_argument("archive")
        parser.add_argument(
            "--dry-run", action="store_true", help="Validate and report without writing"
        )
        parser.add_argument(
            "--author", type=UUID, help="Admin Guest UUID (defaults to the only admin)"
        )

    def handle(self, *args, **options):
        try:
            archive = ZipFile(options["archive"])
        except (OSError, BadZipFile) as exc:
            raise CommandError(str(exc)) from exc

        with archive:
            try:
                memos = read_export(archive, self.stderr.write)
            except (MemosExportError, BadZipFile, OSError) as exc:
                raise CommandError(f"Invalid Memos export: {exc}") from exc

            plan = plan_import(memos, author_id=options["author"])
            self.stdout.write(
                f"memos={len(plan.memos)} public={plan.public_count} "
                f"private={len(plan.memos) - plan.public_count} "
                f"new={len(plan.pending)} existing={plan.existing_count}\n"
                f"images={plan.image_count} public={plan.public_image_count} "
                f"private={plan.image_count - plan.public_image_count} "
                f"resize={plan.resize_count}"
            )
            if options["dry_run"]:
                for message in plan.blockers:
                    self.stderr.write(message)
                self.stdout.write(f"Dry run: no writes, blockers={len(plan.blockers)}")
                return
            if plan.blockers:
                raise CommandError("\n".join(plan.blockers))

            renderer = Markdown()
            count = 0
            for memo in plan.pending:
                try:
                    count += import_memo(archive, memo, plan.author, renderer=renderer)
                except Exception as exc:
                    raise CommandError(f"Import failed for {memo.uid}: {exc}") from exc
            self.stdout.write(f"Imported {count}, skipped {len(plan.memos) - count}")
