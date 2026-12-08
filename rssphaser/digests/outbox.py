"""Sends the queued digest emails: claim a row, send it, retry or give up.

Every digest email is an OutboundEmail row. A row is claimed with one conditional update, so two
schedulers never send the same one, and a row stuck mid-send is held for a person, never re-sent.
"""

import logging
from datetime import datetime, timedelta

from django.db.models import F, Q
from django.utils import timezone

from rssphaser.core.models import InstanceSettings
from rssphaser.digests import message, unsubscribe
from rssphaser.digests.models import DigestRun, OutboundEmail
from rssphaser.digests.schedule import period_label

logger = logging.getLogger(__name__)

Status = OutboundEmail.Status

STUCK_AFTER = timedelta(minutes=15)
MAX_ATTEMPTS = 4  # the first try plus three retries
RETRY_DELAYS = (timedelta(minutes=2), timedelta(minutes=10), timedelta(minutes=30))
UNSUBSCRIBED = "unsubscribed"


def process(*, now: datetime | None = None) -> int:
    """Send the rows that are due, within the per-minute limit; returns how many were claimed."""
    now = now or timezone.now()
    instance = InstanceSettings.get()
    if instance.digest_sending_paused:
        return 0
    recover_stuck(now=now)
    claimed = 0
    for email in _due(now)[: instance.digest_emails_per_minute]:
        if claim(email, now=now):
            deliver(email, now=now)
            claimed += 1
    return claimed


def _due(now: datetime):
    """Pending rows of queued runs whose digest and workspace are not paused, oldest first."""
    return (
        OutboundEmail.objects.filter(
            status=Status.PENDING,
            run__status=DigestRun.Status.QUEUED,
            run__digest__enabled=True,
            run__digest__workspace__digests_paused=False,
        )
        .filter(_is_due(now))
        .select_related("run__digest", "recipient__contact")
        .order_by("created_at", "pk")
    )


def _is_due(now: datetime) -> Q:
    return Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now)


def recover_stuck(*, now: datetime | None = None) -> int:
    """Hold rows that stayed `sending` too long for a person: the send may have gone out."""
    now = now or timezone.now()
    stuck = OutboundEmail.objects.filter(
        status=Status.SENDING, sending_started_at__lt=now - STUCK_AFTER
    )
    run_ids = list(stuck.values_list("run_id", flat=True).distinct())
    count = stuck.update(status=Status.NEEDS_REVIEW)
    _close_finished_runs(run_ids)
    return count


def claim(email: OutboundEmail, *, now: datetime) -> bool:
    """Move one row from pending to sending; False when another scheduler got it first."""
    claimed = OutboundEmail.objects.filter(pk=email.pk, status=Status.PENDING).update(
        status=Status.SENDING,
        attempts=F("attempts") + 1,
        sending_started_at=now,
    )
    if not claimed:
        return False
    email.refresh_from_db()
    return True


def deliver(email: OutboundEmail, *, now: datetime) -> None:
    """Send a claimed row and record the outcome."""
    if email.recipient.unsubscribed_at is not None:
        _fail(email, UNSUBSCRIBED)
    else:
        _send(email, now)
    _close_finished_runs([email.run_id])


def _send(email: OutboundEmail, now: datetime) -> None:
    try:
        sent = message.send_message(_build(email), to=email.email)
    except Exception as error:  # any send problem is retried; the text may hold addresses
        _retry_or_fail(email, now, type(error).__name__)
        return
    if sent:
        email.status = Status.SENT
        email.sent_at = now
        email.error = ""
        email.save(update_fields=["status", "sent_at", "error"])
    else:
        _retry_or_fail(email, now, "SendFailed")


def _build(email: OutboundEmail) -> message.Message:
    run = email.run
    digest = run.digest
    return message.build(
        digest,
        run.items.order_by("position"),
        intro=run.intro,
        subject=run.subject,
        recipient_name=email.recipient.contact.name,
        unsubscribe_url=unsubscribe.url_for(email.recipient),
        period=period_label(run.window_start, run.window_end, digest.time_zone),
    )


def _retry_or_fail(email: OutboundEmail, now: datetime, error: str) -> None:
    logger.warning("Digest email %s failed (attempt %s): %s", email.pk, email.attempts, error)
    if email.attempts >= MAX_ATTEMPTS:
        _fail(email, error)
        return
    email.status = Status.PENDING
    email.next_attempt_at = now + RETRY_DELAYS[email.attempts - 1]
    email.error = error
    email.save(update_fields=["status", "next_attempt_at", "error"])


def _fail(email: OutboundEmail, error: str) -> None:
    email.status = Status.FAILED
    email.error = error
    email.save(update_fields=["status", "error"])


def _close_finished_runs(run_ids: list[int]) -> None:
    """Mark queued runs done once none of their rows is waiting or sending, in one query."""
    DigestRun.objects.filter(pk__in=run_ids, status=DigestRun.Status.QUEUED).exclude(
        emails__status__in=(Status.PENDING, Status.SENDING)
    ).update(status=DigestRun.Status.DONE)
