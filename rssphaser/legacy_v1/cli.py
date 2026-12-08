"""Steps shared by the v1 management commands: find the owner, read the restored v1 data."""

from django.core.management.base import CommandError
from django.db import DatabaseError, connections

from rssphaser.accounts.models import User

from .reader import V1Snapshot, read_snapshot
from .router import V1_ALIAS


def find_owner(username: str) -> User:
    try:
        return User.objects.get_by_natural_key(username)
    except User.DoesNotExist:
        raise CommandError(f"No user is named {username!r}.") from None


def read_v1_snapshot() -> V1Snapshot:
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
