from datetime import UTC, datetime, timedelta

import pytest
from django.core import mail
from django.urls import reverse

from rssphaser.accounts.models import User, Workspace
from rssphaser.core.audit import AuditAction
from rssphaser.core.health import instance_health
from rssphaser.core.models import AuditEntry, InstanceSettings, SchedulerLease
from rssphaser.feeds.models import FeedLink
from rssphaser.sources.models import Source

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
HEALTH_URL = "/admin/health/"


def _source(number, *, failures=0, polled_at=None, url="https://example.com/feed"):
    return Source.objects.create(
        kind="rss",
        config={},
        fetch_key=f"key-{number}",
        display_url=url,
        consecutive_failures=failures,
        last_polled_at=polled_at,
        last_error="timeout" if failures else "",
    )


def test_report_flags_stale_scheduler_and_failing_sources(db):
    instance = InstanceSettings.get()
    instance.scheduler_heartbeat_at = NOW - timedelta(seconds=181)
    instance.save()
    SchedulerLease.objects.create(name="scheduler", holder="host-1", expires_at=NOW)
    polled_at = NOW - timedelta(minutes=5)
    _source(1, failures=5, polled_at=polled_at, url="https://u:pw@example.com/feed?token=abc")
    _source(2, failures=4, polled_at=NOW - timedelta(hours=1))

    report = instance_health(now=NOW)

    assert report.checked_at == NOW
    assert report.heartbeat_age_seconds == 181
    assert report.scheduler_stale is True
    assert report.lease_holder == "host-1"
    assert report.last_poll_at == polled_at
    assert report.sources_total == 2
    (failing,) = report.failing_sources
    assert (failing.kind, failing.failures, failing.last_error) == ("rss", 5, "timeout")
    assert failing.masked_url == "https://example.com/feed?…"


def test_report_without_heartbeat_counts_as_stale(db):
    report = instance_health(now=NOW)
    assert report.heartbeat_at is None and report.heartbeat_age_seconds is None
    assert report.scheduler_stale is True
    assert report.lease_holder == "" and report.last_poll_at is None


def test_recent_heartbeat_is_not_stale(db):
    instance = InstanceSettings.get()
    instance.scheduler_heartbeat_at = NOW - timedelta(seconds=180)
    instance.save()
    assert instance_health(now=NOW).scheduler_stale is False


def test_report_is_a_pure_read_with_fixed_queries(db, django_assert_max_num_queries):
    InstanceSettings.get()
    for number in range(6):
        _source(number, failures=5)
    with django_assert_max_num_queries(5):
        report = instance_health(now=NOW)
    assert len(report.failing_sources) == 6


def test_backup_status_read_from_directory(db, settings, tmp_path):
    (tmp_path / "last-success").write_text("2026-12-07T03:00:00Z wrote backup.sql\n")
    (tmp_path / "last-failure").write_text("2026-12-06T03:00:00Z mariadb-dump failed\n")
    settings.BACKUP_STATUS_DIR = str(tmp_path)

    backup = instance_health(now=NOW).backup

    assert backup.configured is True
    assert backup.last_success_at == datetime(2026, 12, 7, 3, 0, tzinfo=UTC)
    assert backup.last_failure_at == datetime(2026, 12, 6, 3, 0, tzinfo=UTC)
    assert backup.failure_reason == "mariadb-dump failed"


@pytest.mark.parametrize("directory", ["", "missing"])
def test_backup_not_configured_without_a_directory(db, settings, tmp_path, directory):
    settings.BACKUP_STATUS_DIR = str(tmp_path / directory) if directory else ""
    backup = instance_health(now=NOW).backup
    assert backup.configured is False
    assert backup.last_success_at is None and backup.last_failure_at is None


def test_malformed_or_unreadable_backup_files_show_as_unknown(db, settings, tmp_path):
    (tmp_path / "last-success").write_text("not a time at all")
    (tmp_path / "last-failure").mkdir()  # reading a directory raises OSError
    settings.BACKUP_STATUS_DIR = str(tmp_path)

    backup = instance_health(now=NOW).backup

    assert backup.configured is True
    assert backup.last_success_at is None and backup.last_failure_at is None
    assert backup.failure_reason == ""


def test_health_page_shows_the_report(admin_client, settings, tmp_path):
    settings.BACKUP_STATUS_DIR = ""
    _source(1, failures=6, url="https://u:pw@example.com/feed?token=abc")

    response = admin_client.get(HEALTH_URL)

    assert response.status_code == 200
    page = response.content.decode()
    assert "https://example.com/feed?…" in page
    assert "pw@" not in page and "token=abc" not in page
    assert "<script" not in page.split("</head>")[-1] and "style=" not in page


def test_health_page_staff_only(client, db):
    login = reverse("admin:login")
    anonymous = client.get(HEALTH_URL)
    assert anonymous.status_code == 302 and anonymous.url.startswith(login)

    client.force_login(User.objects.create_user("mia", "mia@example.org", "pw-long-enough-1"))
    member = client.get(HEALTH_URL)
    assert member.status_code == 302 and member.url.startswith(login)


def test_instance_settings_page_links_to_health(admin_client):
    InstanceSettings.get()
    page = admin_client.get(reverse("admin:core_instancesettings_changelist"))
    assert HEALTH_URL in page.content.decode()


def _send_test_email(client):
    InstanceSettings.get()
    return client.post(
        reverse("admin:core_instancesettings_changelist"),
        {"action": "send_test_email", "_selected_action": [1]},
        follow=True,
    )


def test_test_email_action_sends_to_admin(admin_client, admin_user, settings):
    settings.EMAIL_CONFIGURED = True
    admin_user.email = "boss@example.org"
    admin_user.save()

    _send_test_email(admin_client)

    (message,) = mail.outbox
    assert message.to == ["boss@example.org"]
    assert AuditEntry.objects.filter(action=AuditAction.TEST_EMAIL_SENT).count() == 1


def test_test_email_action_explains_missing_email_setup(admin_client, settings):
    settings.EMAIL_CONFIGURED = False
    response = _send_test_email(admin_client)
    assert mail.outbox == []
    assert "not configured" in " ".join(str(m) for m in response.context["messages"])


def test_test_email_action_reports_a_failed_send(admin_client, admin_user, settings, monkeypatch):
    settings.EMAIL_CONFIGURED = True
    admin_user.email = "boss@example.org"
    admin_user.save()

    def refuse(self, *args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr("django.core.mail.message.EmailMessage.send", refuse)

    response = _send_test_email(admin_client)

    assert response.status_code == 200
    assert "could not be sent" in " ".join(str(m) for m in response.context["messages"])
    assert not AuditEntry.objects.filter(action=AuditAction.TEST_EMAIL_SENT).exists()


def _deactivate(client, *users):
    return client.post(
        reverse("admin:accounts_user_changelist"),
        {"action": "deactivate_users", "_selected_action": [u.pk for u in users]},
        follow=True,
    )


def test_deactivate_action_records_audit_and_disables_feed_links(admin_client, db):
    user = User.objects.create_user("mia", "mia@example.org", "pw-long-enough-1")
    workspace = Workspace.objects.create(kind="team", name="t", slug="t")
    link = FeedLink.objects.create(user=user, workspace=workspace, label="l", token_hash="h" * 64)

    _deactivate(admin_client, user)

    user.refresh_from_db()
    link.refresh_from_db()
    assert user.is_active is False
    assert link.revoked_at is not None
    entry = AuditEntry.objects.get(action=AuditAction.USER_DEACTIVATED)
    assert entry.target == "mia"


def test_deactivate_action_never_deactivates_the_requesting_admin(admin_client, admin_user):
    _deactivate(admin_client, admin_user)
    admin_user.refresh_from_db()
    assert admin_user.is_active is True
    assert not AuditEntry.objects.filter(action=AuditAction.USER_DEACTIVATED).exists()


def test_reactivate_action_records_audit(admin_client, db):
    user = User.objects.create_user("mia", "mia@example.org", "pw-long-enough-1", is_active=False)

    admin_client.post(
        reverse("admin:accounts_user_changelist"),
        {"action": "reactivate_users", "_selected_action": [user.pk]},
    )

    user.refresh_from_db()
    assert user.is_active is True
    assert AuditEntry.objects.filter(action=AuditAction.USER_REACTIVATED, target="mia").exists()
