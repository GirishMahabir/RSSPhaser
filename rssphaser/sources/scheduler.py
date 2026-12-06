"""The polling runner: renews the scheduler lease and hands due sources to a thread pool."""

import logging
import threading
from concurrent.futures import Executor, ThreadPoolExecutor
from datetime import datetime

from django.db import close_old_connections
from django.db.models import Q
from django.utils import timezone

from rssphaser.core.models import InstanceSettings
from rssphaser.core.services import acquire_lease, release_lease
from rssphaser.sources.models import Source
from rssphaser.sources.pipeline import poll_source

logger = logging.getLogger(__name__)

LEASE_NAME = "scheduler"
LEASE_TTL_SECONDS = 90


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
        source_ids = self._due_source_ids(now)
        for source_id in source_ids:
            self._submit(source_id)
        return len(source_ids)

    def heartbeat(self, now: datetime | None = None) -> None:
        """Record that the scheduler is alive, for the health display."""
        settings = InstanceSettings.get()
        settings.scheduler_heartbeat_at = now or timezone.now()
        settings.save(update_fields=["scheduler_heartbeat_at"])

    def shutdown(self) -> None:
        """Let running polls finish, then give the lease up so another process can take over."""
        self._executor.shutdown(wait=True)
        release_lease(LEASE_NAME, self.holder)

    def _due_source_ids(self, now: datetime) -> list[int]:
        due = Q(next_poll_at__isnull=True) | Q(next_poll_at__lte=now)
        has_enabled_subscription = Q(subscriptions__enabled=True)
        ids = (
            Source.objects.filter(due, has_enabled_subscription)
            .exclude(id__in=self._in_flight_snapshot())
            .order_by("next_poll_at")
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
        self._executor.submit(self._poll, source_id)

    def _poll(self, source_id: int) -> None:
        # Pool threads outlive requests, so drop connections the database has closed.
        close_old_connections()
        try:
            poll_source(source_id)
        except Exception:
            logger.exception("Polling source %s failed", source_id)
        finally:
            with self._in_flight_lock:
                self._in_flight.discard(source_id)

    def _log_lease_change(self, acquired: bool) -> None:
        if acquired and not self._holds_lease:
            logger.info("Scheduler lease acquired by %s; polling", self.holder)
        elif self._holds_lease and not acquired:
            logger.warning("Scheduler lease lost by %s; idle", self.holder)
        self._holds_lease = acquired
