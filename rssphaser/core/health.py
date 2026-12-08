"""What an administrator needs to see about the instance: scheduler, sources, backups, email."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path

from django.conf import settings
from django.db.models import Count, Max, Min, Q
from django.utils import timezone
from django.utils.translation import gettext as _

from rssphaser.core.models import InstanceSettings, SchedulerLease
from rssphaser.digests.models import OutboundEmail
from rssphaser.sources.masking import masked_url
from rssphaser.sources.models import Source, Subscription
from rssphaser.sources.scheduler import LEASE_NAME

STALE_HEARTBEAT = timedelta(seconds=180)
FAILING_SOURCE_THRESHOLD = 5  # consecutive failed polls
EMAIL_FAILURE_WINDOW = timedelta(hours=24)
POLLING_OVERDUE_FACTOR = 2  # no poll for this many intervals means polling has stalled
BACKUP_MAX_AGE = timedelta(hours=48)
# The backup service takes a first dump when it starts; give it this long before "never ran".
FIRST_BACKUP_GRACE = timedelta(hours=1)


@dataclass(frozen=True)
class FailingSource:
    id: int
    kind: str
    masked_url: str
    failures: int
    last_error: str


class BackupProblem(StrEnum):
    FAILED = "failed"  # the latest run failed
    TOO_OLD = "too_old"  # the latest success is older than BACKUP_MAX_AGE
    NEVER_RAN = "never_ran"  # no success on record, and the grace period for the first is over


@dataclass(frozen=True)
class BackupStatus:
    configured: bool
    last_success_at: datetime | None
    last_failure_at: datetime | None
    failure_reason: str
    problem: BackupProblem | None = None

    @property
    def failing(self) -> bool:
        return self.problem is not None


@dataclass(frozen=True)
class HealthReport:
    checked_at: datetime
    heartbeat_at: datetime | None
    heartbeat_age_seconds: int | None
    scheduler_stale: bool
    lease_holder: str
    last_poll_at: datetime | None
    polling_overdue: bool
    sources_total: int
    failing_sources: tuple[FailingSource, ...]
    backup: BackupStatus
    email_configured: bool
    emails_pending: int
    emails_failed_recent: int
    emails_needs_review: int


def instance_health(now: datetime | None = None) -> HealthReport:
    """Read the instance's state; nothing is written."""
    now = now or timezone.now()
    heartbeat_at, poll_interval = _instance_row()
    age = None if heartbeat_at is None else now - heartbeat_at
    last_poll_at = Source.objects.aggregate(latest=Max("last_polled_at"))["latest"]
    emails = _email_counts(now)
    return HealthReport(
        checked_at=now,
        heartbeat_at=heartbeat_at,
        heartbeat_age_seconds=None if age is None else int(age.total_seconds()),
        # No heartbeat at all means the scheduler never ran, which is as bad as a stale one.
        scheduler_stale=age is None or age > STALE_HEARTBEAT,
        lease_holder=_lease_holder(),
        last_poll_at=last_poll_at,
        polling_overdue=_polling_overdue(last_poll_at, poll_interval, now),
        sources_total=Source.objects.count(),
        failing_sources=_failing_sources(),
        backup=_read_backup_status(now),
        email_configured=settings.EMAIL_CONFIGURED,
        emails_pending=emails["pending"],
        emails_failed_recent=emails["failed_recent"],
        emails_needs_review=emails["needs_review"],
    )


def _email_counts(now: datetime) -> dict[str, int]:
    """The outbox in three numbers. A row's last attempt is when it failed."""
    status = OutboundEmail.Status
    failed_since = now - EMAIL_FAILURE_WINDOW
    return OutboundEmail.objects.aggregate(
        pending=Count("pk", filter=Q(status=status.PENDING)),
        failed_recent=Count(
            "pk",
            filter=Q(status=status.FAILED, sending_started_at__gte=failed_since)
            & ~Q(error=OutboundEmail.UNSUBSCRIBED_ERROR),
        ),
        needs_review=Count("pk", filter=Q(status=status.NEEDS_REVIEW)),
    )


def _instance_row() -> tuple[datetime | None, timedelta]:
    """The scheduler heartbeat and the polling interval, in one read.

    Not InstanceSettings.get(): that creates the row when it is missing, and this is a read.
    """
    row = (
        InstanceSettings.objects.filter(pk=1)
        .values("scheduler_heartbeat_at", "poll_interval_minutes")
        .first()
    )
    if row is None:
        default = InstanceSettings._meta.get_field("poll_interval_minutes").default
        return None, timedelta(minutes=default)
    return row["scheduler_heartbeat_at"], timedelta(minutes=row["poll_interval_minutes"])


def _polling_overdue(last_poll_at: datetime | None, interval: timedelta, now: datetime) -> bool:
    baseline = _polling_baseline(last_poll_at)
    if baseline is None:
        return False
    return now - baseline > POLLING_OVERDUE_FACTOR * interval


def _polling_baseline(last_poll_at: datetime | None) -> datetime | None:
    """When polling last made progress; None while there is nothing to poll.

    With no poll ever recorded, the clock starts at the oldest enabled subscription, so a
    broken tick is caught, yet a source added moments ago is not reported as stalled.
    """
    oldest_subscription = Subscription.objects.filter(enabled=True).aggregate(
        oldest=Min("created_at")
    )["oldest"]
    if oldest_subscription is None:
        return None
    return last_poll_at or oldest_subscription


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


def _read_backup_status(now: datetime) -> BackupStatus:
    """The backup job's two status files. A missing, unreadable or malformed file is unknown
    (None), never an error: the page must still open when backups are what is broken."""
    directory = Path(settings.BACKUP_STATUS_DIR) if settings.BACKUP_STATUS_DIR else None
    if directory is None or not directory.is_dir():
        return BackupStatus(False, None, None, "")
    success_at, _ = _read_status_file(directory / "last-success")
    failure_at, reason = _read_status_file(directory / "last-failure")
    problem = _backup_problem(success_at, failure_at, _directory_changed_at(directory), now)
    return BackupStatus(True, success_at, failure_at, reason, problem)


def _directory_changed_at(directory: Path) -> datetime:
    """When the status directory last changed. Until the first status file is written this is
    when it was created, which tells how long the backup service has had to produce one."""
    return datetime.fromtimestamp(directory.stat().st_mtime, tz=UTC)


def _backup_problem(
    success_at: datetime | None,
    failure_at: datetime | None,
    directory_changed_at: datetime,
    now: datetime,
) -> BackupProblem | None:
    """The one place that decides whether backups need an administrator."""
    if failure_at and (success_at is None or failure_at > success_at):
        return BackupProblem.FAILED
    if success_at is None:
        too_long = now - directory_changed_at > FIRST_BACKUP_GRACE
        return BackupProblem.NEVER_RAN if too_long else None
    if now - success_at > BACKUP_MAX_AGE:
        return BackupProblem.TOO_OLD
    return None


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


def polling_overdue_reason() -> str:
    """Says when polling counts as stalled; shared by the health page and the alert email."""
    return _("No source has been polled for more than %(factor)s times the polling interval.") % {
        "factor": POLLING_OVERDUE_FACTOR
    }


def backup_too_old_reason() -> str:
    """Says when a backup counts as too old; shared by the health page and the alert email."""
    hours = int(BACKUP_MAX_AGE.total_seconds() // 3600)
    return _("The last successful backup is more than %(hours)s hours old.") % {"hours": hours}
