from datetime import UTC, datetime, timedelta

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404

from rssphaser.accounts.models import User, WorkspaceMember, validate_hex_color
from rssphaser.core.context import site
from rssphaser.core.models import InstanceSettings
from rssphaser.core.quotas import QuotaExceeded, check_room
from rssphaser.digests.models import (
    Contact,
    Digest,
    DigestRecipient,
    DigestRun,
    OutboundEmail,
)
from rssphaser.digests.permissions import (
    contact_or_404,
    digest_or_404,
    digest_workspace_or_404,
    digests_enabled_or_404,
)
from rssphaser.sources.retention import prune

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice")


@pytest.fixture
def workspace(owner):
    return owner.personal_workspace


def join(workspace, user, role):
    WorkspaceMember.objects.create(workspace=workspace, user=user, role=role)


def make_digest(workspace, name="Weekly"):
    return Digest.objects.create(workspace=workspace, name=name, subject="News")


def set_switches(**fields):
    InstanceSettings.objects.update_or_create(pk=1, defaults=fields)


def test_switch_off_hides_digests(db):
    with pytest.raises(Http404):
        digests_enabled_or_404()
    set_switches(digests_enabled=True)
    with pytest.raises(Http404):
        digests_enabled_or_404()  # collections are still off
    set_switches(collections_enabled=True)
    digests_enabled_or_404()
    set_switches(digests_enabled=False)
    with pytest.raises(Http404):
        digests_enabled_or_404()


def test_context_digests_enabled_needs_both_switches(owner, rf):
    request = rf.get("/")
    request.user = owner
    set_switches(digests_enabled=True)
    assert site(request)["digests_enabled"] is False
    set_switches(collections_enabled=True)
    assert site(request)["digests_enabled"] is True


def test_only_workspace_owner_or_admin_passes(digests_on, owner, workspace):
    team_admin = User.objects.create_user("admin")
    member = User.objects.create_user("member")
    stranger = User.objects.create_user("stranger")
    join(workspace, team_admin, "admin")
    join(workspace, member, "member")

    assert digest_workspace_or_404(owner, workspace.slug) == workspace
    assert digest_workspace_or_404(team_admin, workspace.slug) == workspace
    for refused in (member, stranger):
        with pytest.raises(Http404):
            digest_workspace_or_404(refused, workspace.slug)


def test_signed_out_user_gets_404(digests_on, workspace):
    with pytest.raises(Http404):
        digest_workspace_or_404(AnonymousUser(), workspace.slug)


def test_workspace_check_needs_the_switches(db, owner, workspace):
    with pytest.raises(Http404):
        digest_workspace_or_404(owner, workspace.slug)


def test_digest_or_404_is_scoped_to_the_workspace(digests_on, workspace):
    other = User.objects.create_user("bob").personal_workspace
    digest = make_digest(workspace)
    other_digest = make_digest(other)
    assert digest_or_404(workspace, digest.pk) == digest
    with pytest.raises(Http404):
        digest_or_404(workspace, other_digest.pk)


def test_contact_or_404_is_scoped_to_the_workspace(digests_on, workspace):
    other = User.objects.create_user("bob").personal_workspace
    contact = Contact.objects.create(workspace=workspace, name="A", email="a@example.test")
    foreign = Contact.objects.create(workspace=other, name="B", email="b@example.test")
    assert contact_or_404(workspace, contact.pk) == contact
    with pytest.raises(Http404):
        contact_or_404(workspace, foreign.pk)


def test_contact_email_unique_per_workspace_ignoring_case(db, workspace):
    other = User.objects.create_user("bob").personal_workspace
    first = Contact.objects.create(workspace=workspace, name="A", email="Ann@Example.test")
    assert first.email_key == "ann@example.test"
    with pytest.raises(IntegrityError), transaction.atomic():
        Contact.objects.create(workspace=workspace, name="B", email="ANN@example.test")
    Contact.objects.create(workspace=other, name="C", email="ann@example.test")


def test_digest_name_unique_per_workspace_ignoring_case(db, workspace):
    make_digest(workspace, "Weekly")
    with pytest.raises(IntegrityError), transaction.atomic():
        make_digest(workspace, "WEEKLY")


def test_digest_defaults(db, workspace):
    digest = make_digest(workspace)
    assert (digest.schedule, digest.mode, digest.time_zone) == ("weekly", "review", "UTC")
    assert (digest.weekday, digest.day_of_month, digest.enabled) == (0, 1, True)
    assert digest.send_time.isoformat() == "08:00:00"


def test_workspace_branding_defaults(workspace):
    assert workspace.accent_color == "#b4441c"
    assert workspace.digests_paused is False
    assert workspace.display_brand == workspace.name
    workspace.brand_name = "Acme"
    assert workspace.display_brand == "Acme"


@pytest.mark.parametrize("value", ["#b4441c", "#FFFFFF", "#000000"])
def test_validate_hex_color_accepts(value):
    validate_hex_color(value)


@pytest.mark.parametrize("value", ["b4441c", "#b4441", "#b4441cc", "#gggggg", "red", ""])
def test_validate_hex_color_refuses(value):
    with pytest.raises(ValidationError):
        validate_hex_color(value)


def make_run(digest, status, age_days=0):
    run = DigestRun.objects.create(digest=digest, status=status, window_end=NOW)
    DigestRun.objects.filter(pk=run.pk).update(created_at=NOW - timedelta(days=age_days))
    return run


def test_retention_prunes_final_emails_only(db, workspace):
    digest = make_digest(workspace)
    contact = Contact.objects.create(workspace=workspace, name="A", email="a@example.test")
    recipient = DigestRecipient.objects.create(digest=digest, contact=contact)
    run = make_run(digest, "done")
    for status in OutboundEmail.Status.values:
        # One recipient per status: (run, recipient) is unique.
        other = Contact.objects.create(workspace=workspace, name=status, email=f"{status}@x.test")
        row = OutboundEmail.objects.create(
            run=run,
            recipient=DigestRecipient.objects.create(digest=digest, contact=other),
            email=other.email,
            status=status,
        )
        OutboundEmail.objects.filter(pk=row.pk).update(created_at=NOW - timedelta(days=400))
    OutboundEmail.objects.create(run=run, recipient=recipient, email="new@x.test", status="sent")

    counts = prune(now=NOW)

    assert counts["outbound_emails"] == 3
    left = OutboundEmail.objects.values_list("status", flat=True)
    assert sorted(left) == ["pending", "sending", "sent"]


def test_retention_prunes_old_finished_runs_only(db, workspace):
    digest = make_digest(workspace)
    old = 800
    kept = [
        make_run(digest, "draft", old),
        make_run(digest, "queued", old),
        make_run(digest, "done", age_days=1),
    ]
    make_run(digest, "done", old)
    make_run(digest, "skipped", old)

    counts = prune(now=NOW)

    assert counts["digest_runs"] == 2
    assert sorted(DigestRun.objects.values_list("pk", flat=True)) == sorted(r.pk for r in kept)


def test_quota_messages_for_digest_kinds(db):
    expected = {
        "contacts": ("quota_contacts_per_workspace", "contacts"),
        "digests": ("quota_digests_per_workspace", "digests"),
        "recipients": ("quota_recipients_per_digest", "recipients"),
        "digest_emails": ("quota_digest_emails_per_day", "emails"),
    }
    for kind, (field, noun) in expected.items():
        InstanceSettings.objects.update_or_create(pk=1, defaults={field: 2})
        check_room(kind, used=1)
        with pytest.raises(QuotaExceeded) as refused:
            check_room(kind, used=2)
        assert "2" in str(refused.value.messages[0])
        assert noun in str(refused.value.messages[0])
        InstanceSettings.objects.update_or_create(pk=1, defaults={field: 0})
        check_room(kind, used=10_000)


def test_new_settings_defaults(db):
    settings = InstanceSettings.get()
    assert settings.digests_enabled is False
    assert settings.digest_sending_paused is False
    assert settings.digest_emails_per_minute == 60
    assert settings.quota_contacts_per_workspace == 500
    assert settings.quota_digests_per_workspace == 20
    assert settings.quota_recipients_per_digest == 50
    assert settings.quota_digest_emails_per_day == 500
    assert settings.retention_email_log_days == 180
    assert settings.retention_digest_runs_days == 730
