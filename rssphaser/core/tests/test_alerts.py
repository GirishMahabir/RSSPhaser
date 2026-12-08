import logging
import os
from datetime import UTC, datetime, timedelta
from smtplib import SMTPException
from types import SimpleNamespace

import pytest
from django.core import mail

from rssphaser.accounts.models import User, Workspace
from rssphaser.core import health
from rssphaser.core.alerts import current_alerts, process_alerts
from rssphaser.core.health import instance_health
from rssphaser.core.models import AlertState, InstanceSettings
from rssphaser.sources.management.commands import run_scheduler
from rssphaser.sources.models import Source, Subscription

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
FIVE_MINUTES = timedelta(minutes=5)
ONE_DAY = timedelta(hours=24)


@pytest.fixture
def email_on(settings):
    settings.EMAIL_CONFIGURED = True


@pytest.fixture
def admin_user(db):
    return User.objects.create_superuser("root", email="root@example.com", password="x")


@pytest.fixture
def healthy_scheduler(db):
    """A heartbeat that stays fresh for the day or so a test moves its clock."""
    instance = InstanceSettings.get()
    instance.scheduler_heartbeat_at = NOW + timedelta(days=2)
    instance.save()


def _source(number=1, *, failures=0, polled_at=None):
    return Source.objects.create(
        kind="rss",
        config={},
        fetch_key=f"key-{number}",
        display_url=f"https://user:secret@example.com/feed{number}?token=abc",
        consecutive_failures=failures,
        last_polled_at=polled_at,
        last_error="timeout" if failures else "",
    )


def _subscribe(source):
    workspace = Workspace.objects.create(kind="team", name="W", slug="w")
    return Subscription.objects.create(workspace=workspace, source=source, label="Feed")


def _keys(now=NOW):
    return {alert.key for alert in current_alerts(instance_health(now))}


def test_alert_sent_once_reminded_daily_and_resolved(email_on, admin_user, healthy_scheduler):
    source = _source(failures=5, polled_at=NOW)

    assert process_alerts(NOW) == 1
    assert "[RSSPhaser]" in mail.outbox[0].subject
    assert mail.outbox[0].bcc == ["root@example.com"]
    assert "/admin/health/" in mail.outbox[0].body
    assert "secret" not in mail.outbox[0].body and "example.com/feed1" in mail.outbox[0].body

    assert process_alerts(NOW + FIVE_MINUTES) == 0

    assert process_alerts(NOW + ONE_DAY) == 1
    assert "Reminder" in mail.outbox[1].subject

    Source.objects.filter(pk=source.pk).update(consecutive_failures=0)
    assert process_alerts(NOW + ONE_DAY + FIVE_MINUTES) == 1
    assert "Resolved" in mail.outbox[2].subject
    assert process_alerts(NOW + ONE_DAY + 2 * FIVE_MINUTES) == 0


def test_alert_that_returns_is_raised_again(email_on, admin_user, healthy_scheduler):
    source = _source(failures=5, polled_at=NOW)
    process_alerts(NOW)
    Source.objects.filter(pk=source.pk).update(consecutive_failures=0)
    process_alerts(NOW + FIVE_MINUTES)
    Source.objects.filter(pk=source.pk).update(consecutive_failures=5)

    later = NOW + 2 * FIVE_MINUTES
    assert process_alerts(later) == 1

    state = AlertState.objects.get(key=f"source_failing:{source.id}")
    assert state.raised_at == later and state.resolved_at is None
    assert "Reminder" not in mail.outbox[-1].subject


def test_polling_stalled_detected(healthy_scheduler):
    _subscribe(_source(polled_at=NOW - timedelta(minutes=121)))
    assert _keys() == {"polling_stalled"}

    Source.objects.update(last_polled_at=NOW - timedelta(minutes=10))
    assert _keys() == set()


def test_never_polled_source_is_stalled_only_after_twice_the_interval(healthy_scheduler):
    subscription = _subscribe(_source())
    Subscription.objects.filter(pk=subscription.pk).update(created_at=NOW - timedelta(hours=3))
    assert _keys() == {"polling_stalled"}

    Subscription.objects.update(created_at=NOW - timedelta(minutes=5))
    assert _keys() == set()


def test_polling_stalled_when_scheduler_heartbeat_is_stale(db):
    assert _keys() == {"polling_stalled"}


def test_old_poll_without_subscriptions_is_not_stalled(healthy_scheduler):
    _source(polled_at=NOW - timedelta(days=3))
    assert _keys() == set()


def test_backup_failure_alert(settings, tmp_path, healthy_scheduler):
    settings.BACKUP_STATUS_DIR = str(tmp_path)
    assert _keys() == set()

    (tmp_path / "last-success").write_text("2026-12-07T10:00:00Z")
    (tmp_path / "last-failure").write_text("2026-12-07T11:00:00Z disk full")
    [alert] = current_alerts(instance_health(NOW))
    assert alert.key == "backup_failed" and "disk full" in alert.body

    (tmp_path / "last-failure").unlink()
    assert _keys() == set()

    (tmp_path / "last-success").write_text("2026-12-05T11:59:00Z")  # more than 48 hours ago
    assert _keys() == {"backup_failed"}


def test_backup_that_never_ran_alerts(settings, tmp_path, healthy_scheduler):
    settings.BACKUP_STATUS_DIR = str(tmp_path)
    stamp = (NOW - timedelta(hours=2)).timestamp()
    os.utime(tmp_path, (stamp, stamp))

    [alert] = current_alerts(instance_health(NOW))

    assert alert.key == "backup_failed" and "no backup has completed" in alert.body


def test_no_email_configured_logs_warning(settings, admin_user, healthy_scheduler, caplog):
    settings.EMAIL_CONFIGURED = False
    _source(1, failures=5, polled_at=NOW)
    _source(2, failures=6, polled_at=NOW)

    with caplog.at_level(logging.WARNING, "rssphaser.core.alerts"):
        assert process_alerts(NOW) == 0

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "not configured" in warnings[0].getMessage()
    assert mail.outbox == []
    assert AlertState.objects.count() == 2
    assert all(state.last_sent_at == NOW for state in AlertState.objects.all())


def test_nothing_to_alert_logs_nothing_even_without_email(
    settings, admin_user, healthy_scheduler, caplog
):
    settings.EMAIL_CONFIGURED = False

    with caplog.at_level(logging.WARNING, "rssphaser.core.alerts"):
        assert process_alerts(NOW) == 0

    assert caplog.records == []


def test_failed_send_is_logged_and_retried(
    email_on, admin_user, healthy_scheduler, monkeypatch, caplog
):
    _source(failures=5, polled_at=NOW)

    def refuse(self, *args, **kwargs):
        raise SMTPException("refused")

    with monkeypatch.context() as patch, caplog.at_level(logging.WARNING, "rssphaser.core.mail"):
        patch.setattr("django.core.mail.message.EmailMessage.send", refuse)
        assert process_alerts(NOW) == 0
    assert "Could not send the email" in caplog.text
    assert AlertState.objects.count() == 0

    assert process_alerts(NOW + FIVE_MINUTES) == 1


def _refuse_sending(monkeypatch):
    def refuse(self, *args, **kwargs):
        raise SMTPException("refused")

    monkeypatch.setattr("django.core.mail.message.EmailMessage.send", refuse)


def test_failed_reminder_is_retried_and_keeps_the_old_time(
    email_on, admin_user, healthy_scheduler, monkeypatch
):
    _source(failures=5, polled_at=NOW)
    process_alerts(NOW)
    later = NOW + ONE_DAY

    with monkeypatch.context() as patch:
        _refuse_sending(patch)
        assert process_alerts(later) == 0
    assert AlertState.objects.get().last_sent_at == NOW

    assert process_alerts(later + FIVE_MINUTES) == 1
    assert "Reminder" in mail.outbox[-1].subject
    assert AlertState.objects.get().last_sent_at == later + FIVE_MINUTES


def test_failed_resolved_email_is_retried(email_on, admin_user, healthy_scheduler, monkeypatch):
    source = _source(failures=5, polled_at=NOW)
    process_alerts(NOW)
    Source.objects.filter(pk=source.pk).update(consecutive_failures=0)

    with monkeypatch.context() as patch:
        _refuse_sending(patch)
        assert process_alerts(NOW + FIVE_MINUTES) == 0
    assert AlertState.objects.get().resolved_at is None

    assert process_alerts(NOW + 2 * FIVE_MINUTES) == 1
    assert "Resolved" in mail.outbox[-1].subject
    assert "keeps failing" in mail.outbox[-1].subject
    assert AlertState.objects.get().resolved_at is not None


def test_only_active_superusers_with_email_are_recipients(email_on, admin_user, healthy_scheduler):
    User.objects.create_superuser("noemail", email="", password="x")
    User.objects.create_superuser("gone", email="gone@example.com", password="x", is_active=False)
    User.objects.create_user("staff", email="staff@example.com", password="x", is_staff=True)
    _source(failures=5, polled_at=NOW)

    process_alerts(NOW)

    assert mail.outbox[0].bcc == ["root@example.com"]


def test_alerts_job_runs_only_on_lease_holder(monkeypatch):
    calls = []
    monkeypatch.setattr(run_scheduler.alerts, "process_alerts", lambda: calls.append(True))

    run_scheduler.run_alerts(SimpleNamespace(holds_lease=False))
    assert calls == []

    run_scheduler.run_alerts(SimpleNamespace(holds_lease=True))
    assert calls == [True]


def test_alert_text_follows_thresholds(settings, tmp_path, healthy_scheduler, monkeypatch):
    settings.BACKUP_STATUS_DIR = str(tmp_path)
    monkeypatch.setattr(health, "BACKUP_MAX_AGE", timedelta(hours=72))
    (tmp_path / "last-success").write_text("2026-12-04T11:00:00Z")  # 73 hours before NOW
    [alert] = current_alerts(instance_health(NOW))
    assert "72 hours" in alert.body and "48" not in alert.body


def test_polling_alert_text_follows_the_overdue_factor(healthy_scheduler, monkeypatch):
    monkeypatch.setattr(health, "POLLING_OVERDUE_FACTOR", 3)
    _subscribe(_source(polled_at=NOW - timedelta(days=3)))
    [alert] = current_alerts(instance_health(NOW))
    assert "3 times the polling interval" in alert.body
