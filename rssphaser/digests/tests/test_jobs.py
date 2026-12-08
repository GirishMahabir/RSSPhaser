from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from django.urls import reverse

from rssphaser.accounts.models import User
from rssphaser.core.alerts import EMAILS_FAILING, EMAILS_NEED_REVIEW, alert_title, current_alerts
from rssphaser.core.health import instance_health
from rssphaser.core.models import InstanceSettings
from rssphaser.digests import due, jobs, notify, outbox
from rssphaser.digests.models import Contact, Digest, DigestRecipient, DigestRun, OutboundEmail
from rssphaser.sources.management.commands import run_scheduler

NOW = datetime(2026, 3, 1, 8, tzinfo=UTC)
Status = OutboundEmail.Status


def test_scheduler_registers_mail_jobs_on_the_mail_executor():
    scheduler = run_scheduler.build_scheduler(SimpleNamespace(tick=None, heartbeat=None))
    found = {job.id: job for job in scheduler.get_jobs()}

    assert {"default", "mail"} <= set(scheduler._executors)
    assert found["digests"].executor == found["outbox"].executor == "mail"
    assert found["digests"].trigger.interval == timedelta(seconds=60)
    assert found["outbox"].trigger.interval == timedelta(seconds=30)
    assert found["tick"].executor == "default"


@pytest.fixture
def calls(monkeypatch):
    seen = []
    monkeypatch.setattr(due, "process_due", lambda: seen.append("due"))
    monkeypatch.setattr(notify, "send_reminders", lambda: seen.append("reminders"))
    monkeypatch.setattr(outbox, "process", lambda: seen.append("outbox"))
    return seen


def run_both(holds_lease=True):
    runner = SimpleNamespace(holds_lease=holds_lease)
    jobs.run_digests(runner)
    jobs.run_outbox(runner)


@pytest.mark.usefixtures("digests_on")
def test_jobs_run_for_the_lease_holder(calls):
    run_both()

    assert calls == ["due", "reminders", "outbox"]


@pytest.mark.usefixtures("digests_on")
def test_jobs_do_nothing_without_the_lease(calls):
    run_both(holds_lease=False)

    assert calls == []


@pytest.mark.django_db
def test_jobs_do_nothing_while_digests_are_off(calls):
    InstanceSettings.get()

    run_both()

    assert calls == []


@pytest.fixture
def emails(db):
    workspace = User.objects.create_user("alice").personal_workspace
    digest = Digest.objects.create(workspace=workspace, name="News", subject="News")
    run = DigestRun.objects.create(digest=digest, window_end=NOW, subject="News")
    made = []
    for number in range(5):
        contact = Contact.objects.create(
            workspace=workspace, name=f"c{number}", email=f"c{number}@example.test"
        )
        recipient = DigestRecipient.objects.create(digest=digest, contact=contact)
        made.append(OutboundEmail.objects.create(run=run, recipient=recipient, email=contact.email))
    return made


def set_status(email, status, **fields):
    OutboundEmail.objects.filter(pk=email.pk).update(status=status, **fields)


def test_health_and_alerts_report_failing_and_review_emails(emails):
    recent = NOW - timedelta(hours=1)
    old = NOW - timedelta(hours=30)
    set_status(emails[0], Status.FAILED, sending_started_at=recent)
    set_status(emails[1], Status.FAILED, sending_started_at=old)
    set_status(emails[2], Status.NEEDS_REVIEW)

    report = instance_health(NOW)

    assert (report.emails_pending, report.emails_failed_recent, report.emails_needs_review) == (
        2,
        1,
        1,
    )
    keys = {alert.key for alert in current_alerts(report)}
    assert {EMAILS_FAILING, EMAILS_NEED_REVIEW} <= keys
    assert alert_title(EMAILS_FAILING) != alert_title(EMAILS_NEED_REVIEW)


def test_no_email_alerts_when_the_outbox_is_healthy(emails):
    keys = {alert.key for alert in current_alerts(instance_health(NOW))}

    assert not keys & {EMAILS_FAILING, EMAILS_NEED_REVIEW}


def test_unsubscribed_rows_are_not_counted_as_failing(emails):
    set_status(
        emails[0],
        Status.FAILED,
        sending_started_at=NOW - timedelta(hours=1),
        error=OutboundEmail.UNSUBSCRIBED_ERROR,
    )

    assert instance_health(NOW).emails_failed_recent == 0


def test_rows_of_removed_recipients_are_not_counted_as_failing(emails):
    set_status(
        emails[0],
        Status.FAILED,
        sending_started_at=NOW - timedelta(hours=1),
        error=OutboundEmail.REMOVED_ERROR,
    )

    assert instance_health(NOW).emails_failed_recent == 0


def test_health_page_shows_the_email_queue(admin_client, emails):
    set_status(emails[0], Status.NEEDS_REVIEW)

    page = admin_client.get(reverse("instance_health"))

    html = page.content.decode()
    assert "Email queue" in html
    assert "Waiting to be sent</th><td>4<" in html
    assert "Held for review</th><td>1<" in html
    assert "Failed in the last 24 hours</th><td>0<" in html
