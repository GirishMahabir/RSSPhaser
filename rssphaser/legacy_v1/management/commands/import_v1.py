from django.core.management.base import BaseCommand
from django.db import transaction

from rssphaser.accounts.models import User
from rssphaser.legacy_v1.cli import find_owner, read_v1_snapshot
from rssphaser.legacy_v1.importer import ImportReport, import_snapshot
from rssphaser.legacy_v1.reader import V1Snapshot


class Command(BaseCommand):
    help = (
        "Import a restored v1 database (the 'v1' alias, set by V1_DB_NAME) into a user's "
        "personal workspace. Normally run through deploy/import-v1.sh, which restores the dump."
    )

    def add_arguments(self, parser):
        parser.add_argument("--owner", required=True, help="the user who receives the data")
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="run the whole import, print the report and save nothing",
        )

    def handle(self, *args, owner, dry_run, **options):
        user = find_owner(owner)
        snapshot = read_v1_snapshot()
        report = self._import(snapshot, user, dry_run)
        self._print_report(report)
        if dry_run:
            self.stdout.write("dry run: nothing saved")

    def _import(self, snapshot: V1Snapshot, owner: User, dry_run: bool) -> ImportReport:
        # A dry run marks the outer transaction for rollback instead of raising a private
        # exception: the report is still returned, and the import itself needs no knowledge
        # of dry runs.
        with transaction.atomic():
            report = import_snapshot(snapshot, owner)
            if dry_run:
                transaction.set_rollback(True)
        return report

    def _print_report(self, report: ImportReport) -> None:
        for name, value in vars(report).items():
            shown = ", ".join(value) if isinstance(value, tuple) else value
            self.stdout.write(f"{name}: {shown}")
