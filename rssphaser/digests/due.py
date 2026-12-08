"""The scheduler's side of digests: find the digests whose time has come and run them."""

import logging
import uuid
from datetime import datetime

from django.db.models import QuerySet
from django.utils import timezone

from rssphaser.core.quotas import QuotaExceeded
from rssphaser.digests import notify, runs
from rssphaser.digests import schedule as schedule_module
from rssphaser.digests.models import Digest

logger = logging.getLogger(__name__)


def due_digests(now: datetime) -> QuerySet[Digest]:
    """Scheduled digests whose time has come, in workspaces that have not paused digests."""
    return Digest.objects.filter(
        enabled=True,
        next_run_at__lte=now,
        workspace__digests_paused=False,
    ).exclude(schedule=Digest.Schedule.MANUAL)


def process_due(*, now: datetime | None = None) -> int:
    """Freeze every due digest and approve it or ask for review; returns how many were due.

    One digest that fails is logged and skipped, so it cannot hold back the others."""
    now = now or timezone.now()
    due = list(due_digests(now).select_related("workspace"))
    for digest in due:
        try:
            _process_and_advance(digest, now)
        except Exception:
            logger.exception("Digest %s could not be processed", digest.pk)
    return len(due)


def _process_and_advance(digest: Digest, now: datetime) -> None:
    try:
        _process(digest, now)
    finally:
        # Also when nothing was new, or the digest failed: it must not come due again every
        # minute.
        next_run = schedule_module.next_run_after(schedule_module.Schedule.of(digest), now)
        Digest.objects.filter(pk=digest.pk).update(next_run_at=next_run)


def _process(digest: Digest, now: datetime) -> None:
    if digest.mode == Digest.Mode.REVIEW:
        _ask_for_review(digest, now)
    else:
        _send_automatically(digest, now)


def _ask_for_review(digest: Digest, now: datetime) -> None:
    # Only new items warrant a new message: a draft nobody opened gets the reminder instead.
    run = runs.freeze(digest, now=now)
    if run is not None:
        notify.notify_owners(run)


def _send_automatically(digest: Digest, now: datetime) -> None:
    # A draft left over (for instance after a switch from review) goes out with the new items.
    run = runs.freeze(digest, now=now) or runs.pending_draft(digest)
    if run is None:
        return
    try:
        runs.approve(run, by=None, request_token=uuid.uuid4(), now=now)
    except QuotaExceeded:
        notify.notify_quota_held(run)
