import pytest
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.core.audit import AuditAction
from rssphaser.core.models import AuditEntry, InstanceSettings
from rssphaser.digests.contacts import contacts_with_status
from rssphaser.digests.models import (
    Contact,
    Digest,
    DigestRecipient,
    DigestRun,
    OutboundEmail,
)

pytestmark = pytest.mark.usefixtures("digests_on")


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice")


@pytest.fixture
def workspace(owner):
    return owner.personal_workspace


def url(name, workspace, *args):
    return reverse(name, args=[workspace.slug, *args])


def make_contact(workspace, email="reader@example.test", name="Reader"):
    return Contact.objects.create(workspace=workspace, name=name, email=email)


def make_digest(workspace, name):
    return Digest.objects.create(workspace=workspace, name=name, subject=name)


def test_owner_adds_edits_and_deletes_contacts(client, owner, workspace):
    client.force_login(owner)

    created = client.post(
        url("contact_new", workspace),
        {"name": "  Reader ", "email": "Reader@Example.test", "organization": "Acme"},
    )
    contact = Contact.objects.get(workspace=workspace)
    assert created.status_code == 302
    assert (contact.name, contact.organization) == ("Reader", "Acme")
    assert "Reader" in client.get(url("contact_list", workspace)).content.decode()

    edited = client.post(
        url("contact_edit", workspace, contact.pk),
        {"name": "Reader Two", "email": "two@example.test", "organization": ""},
    )
    contact.refresh_from_db()
    assert edited.status_code == 302
    assert (contact.name, contact.email, contact.email_key) == (
        "Reader Two",
        "two@example.test",
        "two@example.test",
    )

    assert client.get(url("contact_delete", workspace, contact.pk)).status_code == 200
    client.post(url("contact_delete", workspace, contact.pk))
    assert not Contact.objects.exists()
    entry = AuditEntry.objects.get(action=AuditAction.CONTACT_DELETED)
    assert entry.target == f"contact:{contact.pk}"
    assert "two@example.test" not in str(entry.detail) + entry.target


def test_duplicate_email_refused_ignoring_case(client, owner, workspace):
    make_contact(workspace, "reader@example.test")
    client.force_login(owner)

    response = client.post(
        url("contact_new", workspace), {"name": "Other", "email": "READER@example.test"}
    )

    assert response.status_code == 200
    assert Contact.objects.count() == 1


def test_editing_into_another_contacts_email_is_refused(client, owner, workspace):
    make_contact(workspace, "a@example.test", "A")
    other = make_contact(workspace, "b@example.test", "B")
    client.force_login(owner)

    response = client.post(
        url("contact_edit", workspace, other.pk), {"name": "B", "email": "A@example.test"}
    )

    assert response.status_code == 200
    other.refresh_from_db()
    assert other.email == "b@example.test"


def test_delete_removes_contact_from_digests_and_outbox(client, owner, workspace):
    contact = make_contact(workspace)
    digest = make_digest(workspace, "Weekly")
    recipient = DigestRecipient.objects.create(digest=digest, contact=contact)
    run = DigestRun.objects.create(digest=digest, window_end=timezone.now(), subject="s")
    OutboundEmail.objects.create(run=run, recipient=recipient, email=contact.email)
    client.force_login(owner)

    client.post(url("contact_delete", workspace, contact.pk))

    assert not DigestRecipient.objects.exists()
    log = OutboundEmail.objects.get()  # the history and the quota count stay, without the address
    assert (log.recipient, log.email) == (None, "")
    assert Digest.objects.filter(pk=digest.pk).exists()
    assert DigestRun.objects.filter(pk=run.pk).exists()


def test_member_and_stranger_get_404(client, owner, workspace):
    contact = make_contact(workspace)
    member = User.objects.create_user("bob")
    WorkspaceMember.objects.create(workspace=workspace, user=member, role="member")
    stranger = User.objects.create_user("carol")
    addresses = [
        url("contact_list", workspace),
        url("contact_new", workspace),
        url("contact_edit", workspace, contact.pk),
        url("contact_delete", workspace, contact.pk),
    ]

    for user in (member, stranger):
        client.force_login(user)
        for address in addresses:
            assert client.get(address).status_code == 404
            assert client.post(address, {"name": "x", "email": "x@example.test"}).status_code == 404
    assert Contact.objects.count() == 1


def test_admin_may_manage_contacts(client, workspace):
    admin = User.objects.create_user("dave")
    WorkspaceMember.objects.create(workspace=workspace, user=admin, role="admin")
    client.force_login(admin)

    assert client.get(url("contact_list", workspace)).status_code == 200


def test_contact_of_another_workspace_is_404(client, owner, workspace):
    elsewhere = User.objects.create_user("erin").personal_workspace
    foreign = make_contact(elsewhere)
    client.force_login(owner)

    assert client.get(url("contact_edit", workspace, foreign.pk)).status_code == 404
    assert client.post(url("contact_delete", workspace, foreign.pk)).status_code == 404
    assert Contact.objects.filter(pk=foreign.pk).exists()


def test_switch_off_is_404(client, owner, workspace):
    InstanceSettings.objects.filter(pk=1).update(digests_enabled=False)
    client.force_login(owner)

    assert client.get(url("contact_list", workspace)).status_code == 404


def test_contact_quota(client, owner, workspace):
    InstanceSettings.objects.filter(pk=1).update(quota_contacts_per_workspace=1)
    make_contact(workspace)
    client.force_login(owner)

    client.post(url("contact_new", workspace), {"name": "More", "email": "more@example.test"})

    assert Contact.objects.count() == 1


def test_contacts_with_status_counts_digests_and_unsubscribes(workspace):
    contact = make_contact(workspace)
    idle = make_contact(workspace, "idle@example.test", "Idle")
    for name, unsubscribed in (("One", None), ("Two", timezone.now()), ("Three", timezone.now())):
        digest = make_digest(workspace, name)
        DigestRecipient.objects.create(digest=digest, contact=contact, unsubscribed_at=unsubscribed)

    rows = {row.pk: row for row in contacts_with_status(workspace)}

    assert (rows[contact.pk].digest_count, rows[contact.pk].unsubscribed_count) == (3, 2)
    assert (rows[idle.pk].digest_count, rows[idle.pk].unsubscribed_count) == (0, 0)


def test_nav_shows_digests_only_to_owners_when_enabled(client, owner, workspace):
    admin = User.objects.create_user("dave")
    WorkspaceMember.objects.create(workspace=workspace, user=admin, role="admin")
    member = User.objects.create_user("bob")
    WorkspaceMember.objects.create(workspace=workspace, user=member, role="member")
    address = url("collection_list", workspace)
    link = url("digest_list", workspace)

    def nav_has_digests(user):
        client.force_login(user)
        return f'href="{link}"' in client.get(address).content.decode()

    assert nav_has_digests(owner)
    assert nav_has_digests(admin)
    assert not nav_has_digests(member)
    InstanceSettings.objects.filter(pk=1).update(digests_enabled=False)
    assert not nav_has_digests(owner)


def test_deleting_a_contact_leaves_its_address_on_no_outbox_row(client, owner, workspace):
    contact = make_contact(workspace)
    digest = make_digest(workspace, "Weekly")
    run = DigestRun.objects.create(digest=digest, window_end=timezone.now(), subject="s")
    # A row from before an untick-and-re-tick keeps no link; the one after is linked again.
    DigestRecipient.objects.create(digest=digest, contact=contact)
    OutboundEmail.objects.create(run=run, recipient=None, email=contact.email.upper())
    linked = DigestRecipient.objects.get(digest=digest, contact=contact)
    run2 = DigestRun.objects.create(digest=digest, window_end=timezone.now(), subject="s")
    OutboundEmail.objects.create(run=run2, recipient=linked, email=contact.email)
    other = Contact.objects.create(
        workspace=owner.personal_workspace, name="O", email="o@example.test"
    )
    OutboundEmail.objects.create(run=run2, recipient=None, email=other.email)
    client.force_login(owner)

    client.post(url("contact_delete", workspace, contact.pk))

    assert OutboundEmail.objects.count() == 3
    assert not OutboundEmail.objects.filter(email__iexact=contact.email).exists()
    assert OutboundEmail.objects.filter(email=other.email).count() == 1
