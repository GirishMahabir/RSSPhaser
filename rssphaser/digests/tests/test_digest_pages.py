from datetime import UTC, datetime

import pytest
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.core.audit import AuditAction
from rssphaser.core.models import AuditEntry, InstanceSettings
from rssphaser.core.quotas import QuotaExceeded
from rssphaser.digests import services
from rssphaser.digests.models import Contact, Digest, DigestRecipient
from rssphaser.library.models import Collection

pytestmark = pytest.mark.usefixtures("digests_on")


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice", time_zone="Europe/Paris")


@pytest.fixture
def workspace(owner):
    return owner.personal_workspace


@pytest.fixture
def collection(workspace):
    return Collection.objects.create(workspace=workspace, name="Reading")


@pytest.fixture
def contact(workspace):
    return Contact.objects.create(workspace=workspace, name="Reader", email="reader@example.test")


def url(name, workspace, *args):
    return reverse(name, args=[workspace.slug, *args])


def form_data(collection, contact, **changes):
    data = {
        "reply_to": collection.workspace.memberships.get().user_id,
        "name": "Weekly",
        "collections": [collection.pk],
        "recipients": [contact.pk],
        "schedule": "weekly",
        "send_time": "08:00",
        "weekday": "0",
        "day_of_month": "1",
        "time_zone": "Europe/Paris",
        "mode": "review",
        "subject": "News of the week",
        "intro": "",
    }
    data.update(changes)
    return data


def save_args(collection, contact, **changes):
    args = {
        "name": "Weekly",
        "collections": [collection],
        "recipients": [contact],
        "schedule": "weekly",
        "send_time": datetime(2026, 1, 1, 8).time(),
        "weekday": 0,
        "day_of_month": 1,
        "time_zone": "UTC",
        "mode": "review",
        "subject": "News",
        "intro": "",
        "include_summaries": False,
        "reply_to": None,
    }
    args.update(changes)
    return args


def test_owner_creates_edits_and_deletes_a_digest(client, owner, workspace, collection, contact):
    client.force_login(owner)
    page = client.get(url("digest_new", workspace)).content.decode()
    assert 'value="Europe/Paris"' in page  # pre-filled with the creating user's zone
    assert f'<option value="{owner.pk}" selected>' in page  # replies default to the creator

    created = client.post(url("digest_new", workspace), form_data(collection, contact))
    digest = Digest.objects.get(workspace=workspace)
    assert created.status_code == 302
    assert list(digest.collections.all()) == [collection]
    assert digest.recipients.get().contact == contact
    assert digest.next_run_at is not None
    assert digest.reply_to == owner

    edited = client.post(
        url("digest_edit", workspace, digest.pk),
        form_data(collection, contact, name="Monthly", schedule="manual"),
    )
    digest.refresh_from_db()
    assert edited.status_code == 302
    assert (digest.name, digest.next_run_at) == ("Monthly", None)

    assert client.get(url("digest_delete", workspace, digest.pk)).status_code == 200
    client.post(url("digest_delete", workspace, digest.pk))
    assert not Digest.objects.exists()
    entry = AuditEntry.objects.get(action=AuditAction.DIGEST_DELETED)
    assert entry.target == f"digest:{digest.pk}"


def test_list_shows_schedule_recipients_and_state(client, owner, workspace, collection, contact):
    services.save_digest(workspace, **save_args(collection, contact))
    client.force_login(owner)

    page = client.get(url("digest_list", workspace)).content.decode()

    assert "Weekly" in page
    assert "Every Monday at 08:00 (UTC)" in page
    assert url("contact_list", workspace) in page


def test_foreign_collection_or_contact_refused(client, owner, workspace, collection, contact):
    stranger = User.objects.create_user("eve")
    foreign_collection = Collection.objects.create(
        workspace=stranger.personal_workspace, name="Theirs"
    )
    foreign_contact = Contact.objects.create(
        workspace=stranger.personal_workspace, name="Other", email="other@example.test"
    )

    with pytest.raises(ValidationError):
        services.save_digest(workspace, **save_args(foreign_collection, contact))
    with pytest.raises(ValidationError):
        services.save_digest(workspace, **save_args(collection, foreign_contact))
    assert not Digest.objects.exists()

    client.force_login(owner)
    posted = form_data(foreign_collection, contact)
    response = client.post(url("digest_new", workspace), posted)
    assert response.status_code == 200
    assert not Digest.objects.exists()


def test_editing_keeps_unsubscribed_state(workspace, collection, contact):
    other = Contact.objects.create(workspace=workspace, name="B", email="b@example.test")
    digest = services.save_digest(workspace, **save_args(collection, contact))
    DigestRecipient.objects.filter(digest=digest).update(unsubscribed_at=timezone.now())

    services.save_digest(
        workspace,
        digest=digest,
        **save_args(collection, contact, name="Renamed", recipients=[contact, other]),
    )

    kept = DigestRecipient.objects.get(digest=digest, contact=contact)
    assert kept.unsubscribed_at is not None
    assert DigestRecipient.objects.filter(digest=digest).count() == 2

    services.save_digest(
        workspace, digest=digest, **save_args(collection, contact, recipients=[other])
    )
    # The unsubscribed contact's row stays even when unticked; a ticked one would be dropped.
    assert digest.recipients.count() == 2
    services.save_digest(workspace, digest=digest, **save_args(collection, contact, recipients=[]))
    assert list(digest.recipients.values_list("contact", flat=True)) == [contact.pk]


def test_digest_and_recipient_quotas(workspace, collection, contact):
    other = Contact.objects.create(workspace=workspace, name="B", email="b@example.test")
    InstanceSettings.objects.filter(pk=1).update(
        quota_digests_per_workspace=1, quota_recipients_per_digest=1
    )

    with pytest.raises(QuotaExceeded):
        services.save_digest(
            workspace, **save_args(collection, contact, recipients=[contact, other])
        )

    digest = services.save_digest(workspace, **save_args(collection, contact))
    with pytest.raises(QuotaExceeded):
        services.save_digest(workspace, **save_args(collection, contact, name="Second"))
    # Editing the one digest is never a new digest.
    services.save_digest(workspace, digest=digest, **save_args(collection, contact, name="Same"))


def test_next_send_shown_in_words(client, owner, workspace, collection, contact):
    digest = services.save_digest(
        workspace,
        **save_args(collection, contact, schedule="daily", time_zone="Europe/Paris"),
        now=datetime(2026, 12, 8, 12, tzinfo=UTC),
    )
    client.force_login(owner)

    page = client.get(url("digest_edit", workspace, digest.pk)).content.decode()

    assert "Next send:" in page
    assert "Every day at 08:00 (Europe/Paris)" in page


def test_member_viewer_and_stranger_get_404(client, workspace, collection, contact):
    digest = services.save_digest(workspace, **save_args(collection, contact))
    member = User.objects.create_user("bob")
    WorkspaceMember.objects.create(workspace=workspace, user=member, role="member")
    stranger = User.objects.create_user("eve")
    addresses = [
        url("digest_list", workspace),
        url("digest_new", workspace),
        url("digest_edit", workspace, digest.pk),
        url("digest_delete", workspace, digest.pk),
    ]

    for user in (member, stranger):
        client.force_login(user)
        for address in addresses:
            assert client.get(address).status_code == 404
        assert client.post(url("digest_toggle", workspace, digest.pk)).status_code == 404


def test_toggle_disables_and_reenables(client, owner, workspace, collection, contact):
    digest = services.save_digest(workspace, **save_args(collection, contact))
    client.force_login(owner)

    client.post(url("digest_toggle", workspace, digest.pk))
    digest.refresh_from_db()
    assert digest.enabled is False

    Digest.objects.filter(pk=digest.pk).update(disabled_reason="Because")
    client.post(url("digest_toggle", workspace, digest.pk))
    digest.refresh_from_db()
    assert (digest.enabled, digest.disabled_reason) == (True, "")
    assert digest.next_run_at is not None


def test_turning_on_a_digest_without_collections_is_refused(
    client, owner, workspace, collection, contact
):
    digest = services.save_digest(workspace, **save_args(collection, contact))
    digest.collections.clear()
    Digest.objects.filter(pk=digest.pk).update(enabled=False, next_run_at=None)
    client.force_login(owner)

    with pytest.raises(ValidationError):
        services.set_enabled(digest, True)
    client.post(url("digest_toggle", workspace, digest.pk))

    digest.refresh_from_db()
    assert (digest.enabled, digest.next_run_at) == (False, None)


def test_other_workspaces_digest_is_404_under_any_slug(client, owner, workspace, collection):
    stranger = User.objects.create_user("eve")
    theirs = stranger.personal_workspace
    their_collection = Collection.objects.create(workspace=theirs, name="Theirs")
    their_contact = Contact.objects.create(workspace=theirs, name="T", email="t@example.test")
    digest = services.save_digest(theirs, **save_args(their_collection, their_contact))
    client.force_login(owner)
    edit = url("digest_edit", workspace, digest.pk)

    assert client.get(edit).status_code == 404
    assert (
        client.post(edit, form_data(collection, their_contact, name="Hijacked")).status_code == 404
    )
    assert client.post(url("digest_delete", workspace, digest.pk)).status_code == 404
    assert client.post(url("digest_toggle", workspace, digest.pk)).status_code == 404
    assert client.get(url("digest_edit", theirs, digest.pk)).status_code == 404

    digest.refresh_from_db()
    assert (digest.name, digest.enabled) == ("Weekly", True)


def test_unsubscribed_stays_unsubscribed_when_unticked_and_reticked(
    client, owner, workspace, collection, contact
):
    digest = services.save_digest(workspace, **save_args(collection, contact))
    DigestRecipient.objects.filter(digest=digest).update(unsubscribed_at=timezone.now())
    client.force_login(owner)
    edit = url("digest_edit", workspace, digest.pk)

    page = client.get(edit).content.decode()
    assert "Reader (unsubscribed)" in page

    client.post(edit, form_data(collection, contact, recipients=[]))
    assert DigestRecipient.objects.get(digest=digest).unsubscribed_at is not None
    client.post(edit, form_data(collection, contact))

    assert DigestRecipient.objects.get(digest=digest).unsubscribed_at is not None


def test_unsubscribed_recipients_take_no_quota_room(workspace, collection, contact):
    other = Contact.objects.create(workspace=workspace, name="B", email="b@example.test")
    digest = services.save_digest(workspace, **save_args(collection, contact))
    DigestRecipient.objects.filter(digest=digest).update(unsubscribed_at=timezone.now())
    InstanceSettings.objects.filter(pk=1).update(quota_recipients_per_digest=1)

    services.save_digest(
        workspace, digest=digest, **save_args(collection, contact, recipients=[contact, other])
    )

    assert digest.recipients.count() == 2
