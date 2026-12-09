"""The polling runner: renews the scheduler lease and hands due sources to a thread pool."""

import functools
import logging
import threading
from concurrent.futures import Executor, ThreadPoolExecutor
from datetime import datetime

from django.db import close_old_connections, connections
from django.db.models import F, Q
from django.utils import timezone

from rssphaser.core.env import Env
from rssphaser.core.models import InstanceSettings
from rssphaser.core.services import acquire_lease, release_lease
from rssphaser.sources.adapters import instance_wide_kinds, switched_off_kinds
from rssphaser.sources.models import Source
from rssphaser.sources.pipeline import poll_context, poll_source
from rssphaser.sources.services import ensure_instance_wide_sources

logger = logging.getLogger(__name__)
# Context of the log lines that are about the scheduler itself, not one source.
SCHEDULER_JOB = {"job": "scheduler"}

LEASE_NAME = "scheduler"
LEASE_TTL_SECONDS = 90
DEFAULT_FETCH_WORKERS = 5


def fetch_workers() -> int:
    """How many sources are fetched at once; the scheduler and the load-test benchmark agree."""
    return Env().int("FETCH_WORKERS", DEFAULT_FETCH_WORKERS)


def close_connections() -> None:
    """Close this thread's database connections; pool threads should not hold them idle."""
    connections.close_all()


def with_fresh_connections(job):
    """Wrap a scheduled job so it never reuses a connection the database has dropped."""

    @functools.wraps(job)
    def wrapper(*args, **kwargs):
        close_old_connections()
        try:
            return job(*args, **kwargs)
        finally:
            close_old_connections()

    return wrapper


class Runner:
    """Polls due sources, but only while this process holds the database lease."""

    def __init__(self, holder: str, *, fetch_workers: int, executor: Executor | None = None):
        self.holder = holder
        self._executor = executor or ThreadPoolExecutor(fetch_workers)
        self._in_flight: set[int] = set()
        self._in_flight_lock = threading.Lock()
        self._holds_lease = False

    def tick(self, now: datetime | None = None) -> int:
        """Renew the lease and submit every due source; returns how many were submitted."""
        now = now or timezone.now()
        acquired = acquire_lease(LEASE_NAME, self.holder, LEASE_TTL_SECONDS, now=now)
        self._log_lease_change(acquired)
        if not acquired:
            return 0
        self._ensure_instance_wide_sources()
        source_ids = self._due_source_ids(now)
        for source_id in source_ids:
            self._submit(source_id)
        return len(source_ids)

    @property
    def holds_lease(self) -> bool:
        """Whether the last tick held the lease; housekeeping runs only on the holder."""
        return self._holds_lease

    def heartbeat(self, now: datetime | None = None) -> None:
        """Record that the polling scheduler is alive, for the health display."""
        if not self.holds_lease:
            return  # a standby process must not look like the one polling
        settings = InstanceSettings.get()
        settings.scheduler_heartbeat_at = now or timezone.now()
        settings.save(update_fields=["scheduler_heartbeat_at"])

    def shutdown(self) -> None:
        """Let running polls finish, then give the lease up so another process can take over."""
        self._executor.shutdown(wait=True)
        release_lease(LEASE_NAME, self.holder)

    def _ensure_instance_wide_sources(self) -> None:
        """A failure here must not stop the tick: the due sources are still polled."""
        try:
            ensure_instance_wide_sources()
        except Exception:
            logger.exception("Creating the instance-wide sources failed", extra=SCHEDULER_JOB)

    def _due_source_ids(self, now: datetime) -> list[int]:
        due = Q(next_poll_at__isnull=True) | Q(next_poll_at__lte=now)
        # Instance-wide kinds (the KEV catalog) are polled even when nobody subscribes.
        wanted = Q(subscriptions__enabled=True) | Q(kind__in=instance_wide_kinds())
        ids = (
            Source.objects.filter(due, wanted)
            .exclude(kind__in=switched_off_kinds())
            .exclude(id__in=self._in_flight_snapshot())
            .order_by(F("next_poll_at").asc(nulls_first=True))
            .values_list("id", flat=True)
            .distinct()
        )
        return list(ids)

    def _in_flight_snapshot(self) -> set[int]:
        with self._in_flight_lock:
            return set(self._in_flight)

    def _submit(self, source_id: int) -> None:
        with self._in_flight_lock:
            self._in_flight.add(source_id)
        try:
            self._executor.submit(self._poll, source_id)
        except Exception:
            self._leave_flight(source_id)
            raise

    def _leave_flight(self, source_id: int) -> None:
        with self._in_flight_lock:
            self._in_flight.discard(source_id)

    def _poll(self, source_id: int) -> None:
        # Pool threads outlive requests, so drop connections the database has closed.
        close_old_connections()
        try:
            poll_source(source_id)
        except Exception:
            logger.exception("Polling source %s failed", source_id, extra=poll_context(source_id))
        finally:
            self._leave_flight(source_id)
            close_connections()

    def _log_lease_change(self, acquired: bool) -> None:
        if acquired and not self._holds_lease:
            logger.info("Scheduler lease acquired by %s; polling", self.holder, extra=SCHEDULER_JOB)
        elif self._holds_lease and not acquired:
            logger.warning("Scheduler lease lost by %s; idle", self.holder, extra=SCHEDULER_JOB)
        self._holds_lease = acquired
