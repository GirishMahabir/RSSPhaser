from datetime import UTC, datetime, timedelta

import pytest
from django.core import mail

from rssphaser.accounts.models import User
from rssphaser.core.models import InstanceSettings
from rssphaser.digests import message, outbox
from rssphaser.digests.models import (
    Contact,
    Digest,
    DigestRecipient,
    DigestRun,
    DigestRunItem,
    OutboundEmail,
)

pytestmark = pytest.mark.usefixtures("digests_on")

NOW = datetime(2026, 3, 1, 8, tzinfo=UTC)
Status = OutboundEmail.Status


@pytest.fixture
def workspace(db):
    return User.objects.create_user("alice", email="alice@example.test").personal_workspace


@pytest.fixture
def run(workspace):
    digest = Digest.objects.create(workspace=workspace, name="News", subject="News")
    run = DigestRun.objects.create(
        digest=digest, status=DigestRun.Status.QUEUED, window_end=NOW, subject="News"
    )
    DigestRunItem.objects.create(run=run, title="Story", link="https://example.test/a")
    return run


def add_email(run, name="one", **fields):
    contact = Contact.objects.create(
        workspace=run.digest.workspace, name=name, email=f"{name}@example.test"
    )
    recipient = DigestRecipient.objects.create(digest=run.digest, contact=contact)
    return OutboundEmail.objects.create(run=run, recipient=recipient, email=contact.email, **fields)


def reload(email):
    email.refresh_from_db()
    return email


def test_pending_email_is_sent_and_run_completes(run):
    email = add_email(run)

    assert outbox.process(now=NOW) == 1

    email = reload(email)
    assert (email.status, email.sent_at, email.attempts) == (Status.SENT, NOW, 1)
    assert [m.to for m in mail.outbox] == [["one@example.test"]]
    run.refresh_from_db()
    assert run.status == DigestRun.Status.DONE


def test_run_stays_queued_while_a_row_is_waiting(run):
    add_email(run, "one")
    add_email(run, "two", status=Status.PENDING, next_attempt_at=NOW + timedelta(hours=1))

    outbox.process(now=NOW)

    run.refresh_from_db()
    assert run.status == DigestRun.Status.QUEUED


def test_failure_retries_with_backoff_then_fails(run, monkeypatch):
    def refuse(msg, *, to):
        raise ConnectionError("secret@example.test refused")

    monkeypatch.setattr(message, "send_message", refuse)
    email = add_email(run)
    now = NOW
    for delay in outbox.RETRY_DELAYS:
        outbox.process(now=now)
        email = reload(email)
        assert email.status == Status.PENDING
        assert email.next_attempt_at == now + delay
        assert outbox.process(now=now) == 0  # not due yet
        now = email.next_attempt_at

    outbox.process(now=now)

    email = reload(email)
    assert (email.status, email.attempts) == (Status.FAILED, outbox.MAX_ATTEMPTS)
    assert email.error == "ConnectionError"
    run.refresh_from_db()
    assert run.status == DigestRun.Status.DONE


def test_send_that_reports_false_counts_as_a_failure(run, monkeypatch):
    monkeypatch.setattr(message, "send_message", lambda msg, *, to: False)
    email = add_email(run)

    outbox.process(now=NOW)

    assert reload(email).status == Status.PENDING


def test_stuck_sending_becomes_needs_review_and_is_not_resent(run):
    started = NOW - outbox.STUCK_AFTER - timedelta(seconds=1)
    email = add_email(run, status=Status.SENDING, attempts=1, sending_started_at=started)

    assert outbox.recover_stuck(now=NOW) == 1
    outbox.process(now=NOW)

    assert reload(email).status == Status.NEEDS_REVIEW
    assert mail.outbox == []
    run.refresh_from_db()
    assert run.status == DigestRun.Status.DONE


def test_recent_sending_row_is_left_alone(run):
    email = add_email(run, status=Status.SENDING, attempts=1, sending_started_at=NOW)

    assert outbox.recover_stuck(now=NOW + timedelta(minutes=5)) == 0
    assert reload(email).status == Status.SENDING


def test_claim_is_exclusive(run):
    first = add_email(run)
    second = OutboundEmail.objects.get(pk=first.pk)

    assert outbox.claim(first, now=NOW) is True
    assert outbox.claim(second, now=NOW) is False
    assert reload(first).attempts == 1


def test_rate_limit_per_run(run):
    InstanceSettings.objects.filter(pk=1).update(digest_emails_per_minute=2)
    for name in ("a", "b", "c"):
        add_email(run, name)

    assert outbox.process(now=NOW) == 2

    assert OutboundEmail.objects.filter(status=Status.PENDING).count() == 1
    assert outbox.process(now=NOW) == 1


def test_global_and_workspace_pause_hold_rows(run, workspace):
    email = add_email(run)
    InstanceSettings.objects.filter(pk=1).update(digest_sending_paused=True)
    assert outbox.process(now=NOW) == 0

    InstanceSettings.objects.filter(pk=1).update(digest_sending_paused=False)
    workspace.digests_paused = True
    workspace.save()
    assert outbox.process(now=NOW) == 0

    email = reload(email)
    assert (email.status, email.attempts) == (Status.PENDING, 0)
    assert mail.outbox == []


def test_unsubscribed_at_send_time_is_not_sent(run):
    email = add_email(run)
    DigestRecipient.objects.update(unsubscribed_at=NOW)

    outbox.process(now=NOW)

    email = reload(email)
    assert (email.status, email.error) == (Status.FAILED, "unsubscribed")
    assert mail.outbox == []
