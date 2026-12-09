from datetime import UTC, datetime

import pytest
from django.urls import reverse

from rssphaser.accounts.models import User
from rssphaser.core.audit import AuditAction
from rssphaser.core.health import instance_health
from rssphaser.core.models import AuditEntry
from rssphaser.digests.models import Contact, Digest, DigestRecipient, DigestRun, OutboundEmail

NOW = datetime(2026, 3, 1, 8, tzinfo=UTC)
Status = OutboundEmail.Status
LIST_URL = "admin:digests_outboundemail_changelist"


@pytest.fixture
def run(db):
    workspace = User.objects.create_user("alice").personal_workspace
    digest = Digest.objects.create(workspace=workspace, name="News", subject="News")
    return DigestRun.objects.create(
        digest=digest, status=DigestRun.Status.QUEUED, window_end=NOW, subject="News"
    )


def add_email(run, name, status):
    workspace = run.digest.workspace
    contact = Contact.objects.create(workspace=workspace, name=name, email=f"{name}@example.test")
    recipient = DigestRecipient.objects.create(digest=run.digest, contact=contact)
    return OutboundEmail.objects.create(
        run=run, recipient=recipient, email=contact.email, status=status
    )


def post_action(client, action, emails):
    data = {"action": action, "_selected_action": [email.pk for email in emails]}
    return client.post(reverse(LIST_URL), data, follow=True)


def test_page_lists_only_rows_held_for_review_with_the_address_masked(admin_client, run):
    held = add_email(run, "held", Status.NEEDS_REVIEW)
    add_email(run, "pending", Status.PENDING)

    html = admin_client.get(reverse(LIST_URL)).content.decode()

    assert f"/{held.pk}/change/" in html
    assert "h***@example.test" in html
    assert "held@example.test" not in html
    assert "pending" not in html


def test_rows_cannot_be_added_changed_or_deleted(admin_client, run):
    held = add_email(run, "held", Status.NEEDS_REVIEW)

    assert admin_client.get(reverse("admin:digests_outboundemail_add")).status_code == 403
    change = reverse("admin:digests_outboundemail_change", args=[held.pk])
    assert admin_client.post(change, {"status": Status.SENT}).status_code in (200, 403)
    delete = reverse("admin:digests_outboundemail_delete", args=[held.pk])
    assert admin_client.post(delete, {"post": "yes"}).status_code == 403
    held.refresh_from_db()
    assert held.status == Status.NEEDS_REVIEW


def test_mark_sent_resolves_the_row_closes_the_run_and_clears_the_alert(admin_client, run):
    held = add_email(run, "held", Status.NEEDS_REVIEW)
    assert instance_health(NOW).emails_needs_review == 1

    post_action(admin_client, "mark_sent", [held])

    held.refresh_from_db()
    run.refresh_from_db()
    assert held.status == Status.SENT
    assert run.status == DigestRun.Status.DONE
    assert instance_health(NOW).emails_needs_review == 0
    entry = AuditEntry.objects.get(action=AuditAction.OUTBOUND_EMAIL_MARKED_SENT)
    assert entry.target == f"outbound_email:{held.pk}"
    assert entry.workspace == run.digest.workspace
    assert "held@example.test" not in str(entry.detail) + entry.target


def test_mark_failed_resolves_the_row_and_is_audited(admin_client, run):
    held = add_email(run, "held", Status.NEEDS_REVIEW)

    post_action(admin_client, "mark_failed", [held])

    held.refresh_from_db()
    assert held.status == Status.FAILED
    assert held.error == OutboundEmail.MARKED_FAILED_ERROR
    assert AuditEntry.objects.filter(action=AuditAction.OUTBOUND_EMAIL_MARKED_FAILED).count() == 1


def test_actions_only_touch_rows_held_for_review(admin_client, run):
    pending = add_email(run, "pending", Status.PENDING)

    post_action(admin_client, "mark_sent", [pending])

    pending.refresh_from_db()
    assert pending.status == Status.PENDING
    assert not AuditEntry.objects.filter(action=AuditAction.OUTBOUND_EMAIL_MARKED_SENT).exists()


def test_mark_sent_stamps_the_time_it_was_marked(admin_client, run):
    held = add_email(run, "held", Status.NEEDS_REVIEW)

    post_action(admin_client, "mark_sent", [held])

    held.refresh_from_db()
    assert held.sent_at is not None
    assert held.sent_at > NOW


def test_only_superusers_are_offered_the_actions(rf, run):
    from django.contrib.admin.sites import site

    model_admin = site._registry[OutboundEmail]
    staff = User.objects.create_user("staffer", is_staff=True)
    boss = User.objects.create_user("boss", is_staff=True, is_superuser=True)

    def offered(user):
        request = rf.get("/")
        request.user = user
        return set(model_admin.get_actions(request))

    assert offered(staff) == set()
    assert offered(boss) == {"mark_sent", "mark_failed"}


def test_a_row_marked_failed_does_not_open_the_failing_alert(run):
    held = add_email(run, "held", Status.NEEDS_REVIEW)
    from rssphaser.digests import outbox

    outbox.resolve_held([held], status=Status.FAILED, error=OutboundEmail.MARKED_FAILED_ERROR)
    OutboundEmail.objects.update(sending_started_at=NOW)

    assert instance_health(NOW).emails_failed_recent == 0
