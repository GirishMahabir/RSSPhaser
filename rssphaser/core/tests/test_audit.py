from datetime import timedelta

import pytest
from django.contrib.auth import authenticate
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.models import User
from rssphaser.core.audit import AuditAction, record
from rssphaser.core.models import AuditEntry, Event, InstanceSettings
from rssphaser.core.net import client_ip
from rssphaser.feeds import services as feed_services
from rssphaser.sources.retention import prune

PASSWORD = "a-long-test-password-1"


@pytest.fixture
def alice(db):
    return User.objects.create_user("alice", "alice@example.com", PASSWORD)


def only_entry(action):
    return AuditEntry.objects.get(action=action)


def test_sign_in_and_failure_recorded(client, alice):
    client.post(reverse("account_login"), {"login": "alice", "password": "wrong-password-xyz"})
    client.post(reverse("account_login"), {"login": "alice", "password": PASSWORD})
    failed = only_entry(AuditAction.SIGN_IN_FAILED)
    signed_in = only_entry(AuditAction.SIGN_IN)
    assert failed.target == "alice"
    assert failed.actor is None
    assert signed_in.actor == alice
    assert signed_in.actor_label == "alice"
    assert signed_in.ip == "127.0.0.1"
    for entry in AuditEntry.objects.all():
        assert PASSWORD not in repr(vars(entry))
        assert "wrong-password-xyz" not in repr(vars(entry))


def test_failed_sign_in_target_is_truncated(db):
    authenticate(username="x" * 400, password="secret-pw")
    assert len(only_entry(AuditAction.SIGN_IN_FAILED).target) == 255


def test_sign_out_recorded(client, alice):
    client.force_login(alice)
    client.post(reverse("account_logout"))
    assert only_entry(AuditAction.SIGN_OUT).actor == alice


def test_entry_survives_user_deletion(alice):
    record(AuditAction.SIGN_IN, actor=alice)
    alice.delete()
    entry = only_entry(AuditAction.SIGN_IN)
    assert entry.actor is None
    assert entry.actor_label == "alice"


def test_record_takes_the_actor_and_address_from_the_request(alice):
    request = RequestFactory().get("/", REMOTE_ADDR="203.0.113.5")
    request.user = alice
    entry = record(AuditAction.DATA_EXPORTED, request=request, detail={"rows": 3})
    assert (entry.actor, entry.ip, entry.detail) == (alice, "203.0.113.5", {"rows": 3})


def test_client_ip_ignores_forged_forwarded_entries(settings):
    request = RequestFactory().get(
        "/", REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.9"
    )
    settings.TRUST_PROXY_HEADERS = True
    assert client_ip(request) == "203.0.113.9"
    settings.TRUST_PROXY_HEADERS = False
    assert client_ip(request) == "10.0.0.1"


def test_client_ip_falls_back_when_the_forwarded_entry_is_not_an_address(settings):
    settings.TRUST_PROXY_HEADERS = True
    request = RequestFactory().get("/", REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="nonsense")
    assert client_ip(request) == "10.0.0.1"


def test_client_ip_without_a_request_is_none():
    assert client_ip(None) is None


def test_audit_admin_is_read_only(admin_client):
    entry = record(AuditAction.SIGN_IN)
    assert admin_client.get("/admin/core/auditentry/").status_code == 200
    assert admin_client.get("/admin/core/auditentry/add/").status_code == 403
    assert admin_client.post(f"/admin/core/auditentry/{entry.pk}/delete/").status_code == 403
    change = admin_client.post(f"/admin/core/auditentry/{entry.pk}/change/", {"target": "x"})
    assert change.status_code in (200, 403)
    entry.refresh_from_db()
    assert entry.target == ""


def test_instance_settings_change_records_field_names_only(admin_client):
    url = "/admin/core/instancesettings/1/change/"
    current = InstanceSettings.get()
    data = {
        field.name: getattr(current, field.name)
        for field in InstanceSettings._meta.concrete_fields
        if field.name not in ("id", "legacy_feed_user", "scheduler_heartbeat_at")
        and getattr(current, field.name) is not False
    }
    data["recent_item_days"] = 9
    response = admin_client.post(url, data)
    assert response.status_code == 302
    entry = only_entry(AuditAction.INSTANCE_SETTINGS_CHANGED)
    assert entry.detail == {"fields": ["recent_item_days"]}


def test_feed_link_create_and_revoke_recorded(alice):
    workspace = alice.personal_workspace
    link, _token = feed_services.create_feed_link(alice, workspace, "Phone")
    feed_services.revoke(link)
    created = only_entry(AuditAction.FEED_LINK_CREATED)
    revoked = only_entry(AuditAction.FEED_LINK_REVOKED)
    assert (created.actor, created.workspace, created.target) == (alice, workspace, "Phone")
    assert revoked.target == "Phone"


def test_password_change_is_recorded(client, alice):
    client.force_login(alice)
    client.post(
        reverse("account_change_password"),
        {
            "oldpassword": PASSWORD,
            "password1": "another-long-pass-2",
            "password2": "another-long-pass-2",
        },
    )
    assert only_entry(AuditAction.PASSWORD_CHANGED).actor == alice


def test_prune_audit_and_events(db):
    now = timezone.now()
    InstanceSettings.objects.update_or_create(pk=1, defaults={"retention_audit_days": 365})
    old = record(AuditAction.SIGN_IN)
    recent = record(AuditAction.SIGN_OUT)
    AuditEntry.objects.filter(pk=old.pk).update(created_at=now - timedelta(days=366))
    AuditEntry.objects.filter(pk=recent.pk).update(created_at=now - timedelta(days=364))
    Event.objects.create(kind="k", created_at=now - timedelta(days=31))
    kept = Event.objects.create(kind="k", created_at=now - timedelta(days=29))
    counts = prune(now=now)
    assert list(AuditEntry.objects.all()) == [recent]
    assert list(Event.objects.all()) == [kept]
    assert (counts["audit_entries"], counts["events"]) == (1, 1)
