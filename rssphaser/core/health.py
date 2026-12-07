"""What an administrator needs to see about the instance: scheduler, sources, backups, email."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.db.models import Max
from django.utils import timezone

from rssphaser.core.models import InstanceSettings, SchedulerLease
from rssphaser.sources.masking import masked_url
from rssphaser.sources.models import Source
from rssphaser.sources.scheduler import LEASE_NAME

STALE_HEARTBEAT = timedelta(seconds=180)
FAILING_SOURCE_THRESHOLD = 5  # consecutive failed polls


@dataclass(frozen=True)
class FailingSource:
    id: int
    kind: str
    masked_url: str
    failures: int
    last_error: str


@dataclass(frozen=True)
class BackupStatus:
    configured: bool
    last_success_at: datetime | None
    last_failure_at: datetime | None
    failure_reason: str


@dataclass(frozen=True)
class HealthReport:
    checked_at: datetime
    heartbeat_at: datetime | None
    heartbeat_age_seconds: int | None
    scheduler_stale: bool
    lease_holder: str
    last_poll_at: datetime | None
    sources_total: int
    failing_sources: tuple[FailingSource, ...]
    backup: BackupStatus
    email_configured: bool


def instance_health(now: datetime | None = None) -> HealthReport:
    """Read the instance's state; nothing is written."""
    now = now or timezone.now()
    heartbeat_at = _heartbeat_at()
    age = None if heartbeat_at is None else now - heartbeat_at
    return HealthReport(
        checked_at=now,
        heartbeat_at=heartbeat_at,
        heartbeat_age_seconds=None if age is None else int(age.total_seconds()),
        # No heartbeat at all means the scheduler never ran, which is as bad as a stale one.
        scheduler_stale=age is None or age > STALE_HEARTBEAT,
        lease_holder=_lease_holder(),
        last_poll_at=Source.objects.aggregate(latest=Max("last_polled_at"))["latest"],
        sources_total=Source.objects.count(),
        failing_sources=_failing_sources(),
        backup=read_backup_status(),
        email_configured=settings.EMAIL_CONFIGURED,
    )


def _heartbeat_at() -> datetime | None:
    # Not InstanceSettings.get(): that creates the row when it is missing, and this is a read.
    return (
        InstanceSettings.objects.filter(pk=1)
        .values_list("scheduler_heartbeat_at", flat=True)
        .first()
    )


def _lease_holder() -> str:
    lease = SchedulerLease.objects.filter(name=LEASE_NAME).first()
    return lease.holder if lease else ""


def _failing_sources() -> tuple[FailingSource, ...]:
    failing = Source.objects.filter(consecutive_failures__gte=FAILING_SOURCE_THRESHOLD)
    return tuple(
        FailingSource(
            id=source.id,
            kind=source.kind,
            masked_url=masked_url(source.display_url),
            failures=source.consecutive_failures,
            last_error=source.last_error,
        )
        for source in failing.order_by("-consecutive_failures", "id")
    )


def read_backup_status() -> BackupStatus:
    """The backup job's two status files. A missing, unreadable or malformed file is unknown
    (None), never an error: the page must still open when backups are what is broken."""
    directory = Path(settings.BACKUP_STATUS_DIR) if settings.BACKUP_STATUS_DIR else None
    if directory is None or not directory.is_dir():
        return BackupStatus(False, None, None, "")
    success_at, _ = _read_status_file(directory / "last-success")
    failure_at, reason = _read_status_file(directory / "last-failure")
    return BackupStatus(True, success_at, failure_at, reason)


def _read_status_file(path: Path) -> tuple[datetime | None, str]:
    """A status file holds one line: an ISO time, a space and a reason (deploy/backup.sh)."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None, ""
    time_text, _, reason = text.partition(" ")
    try:
        when = datetime.fromisoformat(time_text)
    except ValueError:
        return None, ""
    if when.tzinfo is None:
        return None, ""  # the script writes UTC with a Z; a time without a zone is not ours
    return when, reason.strip()
