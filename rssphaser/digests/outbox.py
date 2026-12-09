"""Sends the queued digest emails: claim a row, send it, retry or give up.

Every digest email is an OutboundEmail row. A row is claimed with one conditional update, so two
schedulers never send the same one, and a row stuck mid-send is held for a person, never re-sent.
"""

import logging
from collections.abc import Callable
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
ONE_MINUTE = timedelta(minutes=1)
SEND_FAILED = "SendFailed"  # send_message returned False: the mailer reported the failure


def process(*, now: datetime | None = None) -> int:
    """Send the rows that are due, within the per-minute limit; returns how many were claimed.

    Rows are stamped with the time they were claimed and sent, read when it happens, unless
    `now` is given (tests): then every stamp is `now`.
    """
    clock = (lambda: now) if now else timezone.now
    tick = clock()
    instance = InstanceSettings.get()
    if instance.digest_sending_paused:
        return 0
    recover_stuck(now=tick)
    claimed = 0
    for email in _due(tick)[: _budget(instance, tick)]:
        if claim(email, now=clock()):
            deliver(email, clock=clock)
            claimed += 1
    _close_finished_runs()
    return claimed


def _budget(instance: InstanceSettings, now: datetime) -> int:
    """What is left of the per-minute limit: rows started in the last minute are spent."""
    spent = OutboundEmail.objects.filter(sending_started_at__gt=now - ONE_MINUTE).count()
    return max(instance.digest_emails_per_minute - spent, 0)


def _due(now: datetime):
    """Pending rows of queued runs in workspaces that are not paused, oldest first."""
    return (
        OutboundEmail.objects.filter(
            status=Status.PENDING,
            run__status=DigestRun.Status.QUEUED,
            run__digest__workspace__digests_paused=False,
        )
        .filter(_is_due(now))
        .select_related("recipient__contact", "run__digest")
        .order_by("created_at", "pk")
    )


def _is_due(now: datetime) -> Q:
    return Q(next_attempt_at__isnull=True) | Q(next_attempt_at__lte=now)


def recover_stuck(*, now: datetime | None = None) -> int:
    """Hold rows that stayed `sending` too long for a person: the send may have gone out."""
    now = now or timezone.now()
    return OutboundEmail.objects.filter(
        status=Status.SENDING, sending_started_at__lt=now - STUCK_AFTER
    ).update(status=Status.NEEDS_REVIEW)


def claim(email: OutboundEmail, *, now: datetime) -> bool:
    """Move one row from pending to sending; False when another scheduler got it first."""
    claimed = OutboundEmail.objects.filter(pk=email.pk, status=Status.PENDING).update(
        status=Status.SENDING,
        attempts=F("attempts") + 1,
        sending_started_at=now,
    )
    if claimed:
        # Only the claimed fields: the recipient read with the row stays as it was.
        email.refresh_from_db(fields=["status", "attempts", "sending_started_at"])
    return bool(claimed)


def deliver(email: OutboundEmail, *, clock: Callable[[], datetime]) -> None:
    """Send a claimed row and record the outcome, stamped with `clock()` after the send."""
    refusal = _refusal(email)
    if refusal:
        _record(email, status=Status.FAILED, error=refusal)
        return
    try:
        sent = message.send_message(_build(email), to=email.email)
    except Exception as error:  # the message can hold addresses: only the class name is stored
        logger.warning("Digest email %s could not be sent", email.pk, exc_info=True)
        _retry_or_fail(email, clock(), type(error).__name__)
        return
    if sent:
        _record(email, status=Status.SENT, sent_at=clock(), error="")
    else:
        _retry_or_fail(email, clock(), SEND_FAILED)


def _refusal(email: OutboundEmail) -> str:
    """Why this row must not be sent, or an empty string."""
    if email.recipient is None:
        return OutboundEmail.REMOVED_ERROR
    if email.recipient.unsubscribed_at is not None:
        return OutboundEmail.UNSUBSCRIBED_ERROR
    return ""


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
    if email.attempts >= MAX_ATTEMPTS:
        _record(email, status=Status.FAILED, error=error)
        return
    retry_at = now + RETRY_DELAYS[email.attempts - 1]
    _record(email, status=Status.PENDING, next_attempt_at=retry_at, error=error)


def _record(email: OutboundEmail, **fields) -> None:
    """Write an outcome only while the row is still `sending`, so a row a person is
    reviewing is never overwritten."""
    OutboundEmail.objects.filter(pk=email.pk, status=Status.SENDING).update(**fields)


def resolve_held(
    emails: list[OutboundEmail], *, status: str, error: str = ""
) -> list[OutboundEmail]:
    """Close rows held for review as sent or failed, on a person's word; returns the rows it
    changed. Only rows still held change, and the runs they kept open are closed. A row marked
    sent gets the time it was marked."""
    held = OutboundEmail.objects.filter(status=Status.NEEDS_REVIEW)
    changes = {"status": status, "error": error}
    if status == Status.SENT:
        changes["sent_at"] = timezone.now()
    resolved = [email for email in emails if held.filter(pk=email.pk).update(**changes)]
    _close_finished_runs()
    return resolved


def _close_finished_runs() -> None:
    """Mark queued runs done once none of their rows is waiting or sending, in one query."""
    DigestRun.objects.filter(status=DigestRun.Status.QUEUED).exclude(
        emails__status__in=(Status.PENDING, Status.SENDING)
    ).update(status=DigestRun.Status.DONE)
