from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connections, transaction

from rssphaser.accounts.models import User
from rssphaser.legacy_v1.importer import ImportReport, import_snapshot
from rssphaser.legacy_v1.reader import V1Snapshot, read_snapshot
from rssphaser.legacy_v1.router import V1_ALIAS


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
        user = self._find_owner(owner)
        snapshot = self._read_v1()
        report = self._import(snapshot, user, dry_run)
        self._print_report(report)
        if dry_run:
            self.stdout.write("dry run: nothing saved")

    def _find_owner(self, username: str) -> User:
        try:
            return User.objects.get_by_natural_key(username)
        except User.DoesNotExist:
            raise CommandError(f"No user is named {username!r}.") from None

    def _read_v1(self) -> V1Snapshot:
        if V1_ALIAS not in connections.databases:
            raise CommandError(
                "V1_DB_NAME is not set, so there is no v1 database to read. Restore the dump "
                "with deploy/import-v1.sh, or set V1_DB_NAME to the database that holds it."
            )
        try:
            return read_snapshot(using=V1_ALIAS)
        except DatabaseError as error:
            name = connections.databases[V1_ALIAS]["NAME"]
            raise CommandError(f"Cannot read the v1 database {name!r}: {error}") from error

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
