import pytest
from django.core import mail
from django.urls import reverse

from rssphaser.accounts.models import User, Workspace, WorkspaceMember
from rssphaser.core import throttle
from rssphaser.core.models import AuditEntry, Event
from rssphaser.filtering import services as filtering_services
from rssphaser.library import sharing
from rssphaser.library.models import AutoSaveRule, Collection, CollectionShare

pytestmark = pytest.mark.usefixtures("collections_on")


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice", email="alice@example.org")


@pytest.fixture
def workspace(owner):
    return owner.personal_workspace


@pytest.fixture
def collection(workspace):
    return Collection.objects.create(workspace=workspace, name="Reading")


@pytest.fixture
def bob(db):
    return User.objects.create_user("bob", email="Bob@Example.org", display_name="Bob B.")


def detail_url(workspace, collection):
    return reverse("collection_detail", args=[workspace.slug, collection.pk])


def post(client, name, workspace, collection, *args, **data):
    address = reverse(name, args=[workspace.slug, collection.pk, *args])
    return client.post(address, data)


def share_with(collection, user, role="viewer"):
    return CollectionShare.objects.create(collection=collection, user=user, role=role)


def test_owner_shares_by_username_or_email(client, owner, workspace, collection, bob):
    carol = User.objects.create_user("carol", email="carol@example.org")
    client.force_login(owner)

    by_name = post(client, "share_new", workspace, collection, identifier="BOB", role="viewer")
    by_email = post(
        client, "share_new", workspace, collection, identifier="Carol@EXAMPLE.org", role="editor"
    )

    assert by_name.status_code == by_email.status_code == 302
    assert CollectionShare.objects.get(collection=collection, user=bob).role == "viewer"
    assert CollectionShare.objects.get(collection=collection, user=carol).role == "editor"
    assert AuditEntry.objects.filter(action="collection_shared").count() == 2
    event = Event.objects.get(kind="collection.shared", workspace=bob.personal_workspace)
    assert event.payload["collection"] == collection.pk


def test_share_refuses_inactive_unknown_and_owner(client, owner, workspace, collection, bob):
    bob.is_active = False
    bob.save()
    colleague = User.objects.create_user("dana")
    WorkspaceMember.objects.create(workspace=workspace, user=colleague, role="admin")
    client.force_login(owner)

    for identifier in ("bob", "nobody", "alice", "dana", "  "):
        post(client, "share_new", workspace, collection, identifier=identifier, role="viewer")

    assert not CollectionShare.objects.exists()
    assert not AuditEntry.objects.filter(action="collection_shared").exists()
    with pytest.raises(sharing.SharingError, match="No active user has that name or address."):
        sharing.share(collection, "bob", "viewer", request=client)


def test_sharing_again_changes_the_role(owner, collection, bob, rf):
    request = rf.post("/")
    request.user = owner

    sharing.share(collection, "bob", "viewer", request=request)
    sharing.share(collection, "bob", "editor", request=request)

    assert CollectionShare.objects.get(user=bob).role == "editor"
    assert AuditEntry.objects.filter(action="collection_share_changed").count() == 1


def test_role_change_and_unshare_audited(client, owner, workspace, collection, bob):
    row = share_with(collection, bob)
    client.force_login(owner)

    post(client, "share_role", workspace, collection, row.pk, role="editor")
    row.refresh_from_db()
    post(client, "share_delete", workspace, collection, row.pk)

    assert row.role == "editor"
    assert not CollectionShare.objects.exists()
    changed = AuditEntry.objects.get(action="collection_share_changed")
    assert changed.detail == {"collection": collection.pk, "role": "editor"}
    assert changed.actor == owner
    assert AuditEntry.objects.filter(action="collection_unshared").count() == 1


def test_shared_user_sees_collection_with_role(client, owner, collection, bob):
    share_with(collection, bob, "editor")
    client.force_login(bob)

    response = client.get(reverse("collection_list", args=[bob.personal_workspace.slug]))

    assert response.status_code == 200
    content = response.content.decode()
    assert "Reading" in content
    assert "Editor" in content
    assert (
        'id="share"'
        not in client.get(detail_url(bob.personal_workspace, collection)).content.decode()
    )


def test_owner_sees_names_and_roles_in_share_list(client, owner, workspace, collection, bob):
    share_with(collection, bob, "viewer")
    client.force_login(owner)

    content = client.get(detail_url(workspace, collection)).content.decode()

    assert 'id="share"' in content
    assert "Bob B." in content


def test_revoked_or_downgraded_user_post_changes_nothing(client, owner, collection, bob):
    team = Workspace.objects.create(kind="team", name="Team", slug="team")
    team_collection = Collection.objects.create(workspace=team, name="Team reading")
    carol = User.objects.create_user("carol")
    membership = WorkspaceMember.objects.create(workspace=team, user=bob, role="admin")
    WorkspaceMember.objects.create(workspace=team, user=owner, role="owner")
    carol_share = share_with(team_collection, carol, "viewer")
    client.force_login(bob)
    assert (
        post(client, "share_role", team, team_collection, carol_share.pk, role="editor").status_code
        == 302
    )

    carol_share.role = "viewer"
    carol_share.save()
    membership.role = "member"
    membership.save()
    downgraded = post(client, "share_role", team, team_collection, carol_share.pk, role="editor")
    membership.delete()
    revoked = post(client, "share_delete", team, team_collection, carol_share.pk)

    assert downgraded.status_code == revoked.status_code == 404
    carol_share.refresh_from_db()
    assert carol_share.role == "viewer"


def test_only_owner_manages_shares(client, owner, workspace, collection, bob):
    editor = User.objects.create_user("erin")
    viewer = User.objects.create_user("vic")
    stranger = User.objects.create_user("sam")
    share_with(collection, editor, "editor")
    share_with(collection, viewer, "viewer")
    target = share_with(collection, bob, "viewer")

    for user in (editor, viewer, stranger):
        client.force_login(user)
        workspace_of_user = user.personal_workspace
        responses = [
            post(client, "share_new", workspace_of_user, collection, identifier="x", role="viewer"),
            post(client, "share_role", workspace_of_user, collection, target.pk, role="editor"),
            post(client, "share_delete", workspace_of_user, collection, target.pk),
            post(client, "collection_transfer", workspace_of_user, collection, share=target.pk),
        ]
        assert [response.status_code for response in responses] == [404] * 4

    assert CollectionShare.objects.get(pk=target.pk).role == "viewer"


def transfer_to(client, owner, workspace, collection, bob):
    row = share_with(collection, bob, "editor")
    client.force_login(owner)
    return post(client, "collection_transfer", workspace, collection, share=row.pk)


def test_transfer_moves_collection_and_keeps_old_owner_as_editor(
    client, owner, workspace, collection, bob
):
    response = transfer_to(client, owner, workspace, collection, bob)

    collection.refresh_from_db()
    assert response.status_code == 302
    assert collection.workspace == bob.personal_workspace
    assert not CollectionShare.objects.filter(user=bob).exists()
    assert CollectionShare.objects.get(user=owner).role == "editor"
    entry = AuditEntry.objects.get(action="collection_transferred")
    assert entry.workspace == workspace
    kinds = Event.objects.filter(kind="collection.transferred")
    assert {event.workspace for event in kinds} == {workspace, bob.personal_workspace}


def test_transfer_deletes_previous_owners_rules(client, owner, workspace, collection, bob):
    keyword_list = filtering_services.create_list(workspace, "Words")
    rule = AutoSaveRule.objects.create(workspace=workspace, name="R", target=collection)
    rule.keyword_lists.add(keyword_list)
    other = Collection.objects.create(workspace=workspace, name="Other")
    other_rule = AutoSaveRule.objects.create(workspace=workspace, name="O", target=other)

    transfer_to(client, owner, workspace, collection, bob)

    other_rule.refresh_from_db()
    assert not AutoSaveRule.objects.filter(pk=rule.pk).exists()
    assert other_rule.enabled is True
    assert other_rule.target == other


def test_new_owner_neither_sees_nor_toggles_old_owners_rules(
    client, owner, workspace, collection, bob
):
    rule = AutoSaveRule.objects.create(workspace=workspace, name="Secret rule", target=collection)
    transfer_to(client, owner, workspace, collection, bob)
    client.force_login(bob)
    bob_workspace = bob.personal_workspace

    page = client.get(detail_url(bob_workspace, collection))
    toggle = post(client, "rule_toggle", bob_workspace, collection, rule.pk)

    assert "Secret rule" not in page.content.decode()
    assert toggle.status_code == 404
    assert not AutoSaveRule.objects.filter(pk=rule.pk).exists()


def test_failed_email_does_not_undo_the_transfer(
    client, owner, workspace, collection, bob, django_capture_on_commit_callbacks, monkeypatch
):
    monkeypatch.setattr("rssphaser.library.sharing.mail.send", lambda *args, **kwargs: False)
    row = share_with(collection, bob, "editor")
    client.force_login(owner)

    with django_capture_on_commit_callbacks(execute=True):
        response = post(client, "collection_transfer", workspace, collection, share=row.pk)

    collection.refresh_from_db()
    assert response.status_code == 302
    assert collection.workspace == bob.personal_workspace


def test_transfer_refused_on_name_clash(client, owner, workspace, collection, bob):
    Collection.objects.create(workspace=bob.personal_workspace, name="  reading ")
    rules = AutoSaveRule.objects.create(workspace=workspace, name="R", target=collection)

    response = transfer_to(client, owner, workspace, collection, bob)

    collection.refresh_from_db()
    rules.refresh_from_db()
    assert response.status_code == 302
    assert collection.workspace == workspace
    assert CollectionShare.objects.get(user=bob).role == "editor"
    assert not CollectionShare.objects.filter(user=owner).exists()
    assert rules.enabled is True
    assert not AuditEntry.objects.filter(action="collection_transferred").exists()
    with pytest.raises(sharing.SharingError, match="Rename this one first"):
        sharing.transfer(collection, bob, request=response.wsgi_request)


def test_transfer_needs_a_share(owner, collection, bob, rf):
    request = rf.post("/")
    request.user = owner

    with pytest.raises(sharing.SharingError):
        sharing.transfer(collection, bob, request=request)

    collection.refresh_from_db()
    assert collection.workspace == owner.personal_workspace


def test_transfer_emails_both_after_commit(
    client, owner, workspace, collection, bob, django_capture_on_commit_callbacks
):
    row = share_with(collection, bob, "editor")
    client.force_login(owner)

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        post(client, "collection_transfer", workspace, collection, share=row.pk)
    assert mail.outbox == []
    for callback in callbacks:
        callback()

    recipients = {address for message in mail.outbox for address in message.to}
    assert recipients == {bob.email, owner.email}
    assert all("Reading" in message.body for message in mail.outbox)


def test_transfer_skips_users_without_email(
    client, owner, workspace, collection, django_capture_on_commit_callbacks
):
    quiet = User.objects.create_user("quiet")
    row = share_with(collection, quiet, "editor")
    client.force_login(owner)

    with django_capture_on_commit_callbacks(execute=True):
        post(client, "collection_transfer", workspace, collection, share=row.pk)

    assert [message.to for message in mail.outbox] == [["alice@example.org"]]


def test_transfer_form_offers_only_active_share_holders(client, owner, workspace, collection, bob):
    row = share_with(collection, bob, "editor")
    User.objects.filter(pk=bob.pk).update(is_active=False)
    client.force_login(owner)

    page = client.get(detail_url(workspace, collection))
    response = post(client, "collection_transfer", workspace, collection, share=row.pk)

    collection.refresh_from_db()
    assert list(page.context["transfer_form"].fields["share"].queryset) == []
    assert response.status_code == 200  # the form refuses the choice
    assert collection.workspace == workspace


def test_transfer_service_refuses_a_deactivated_user(client, owner, workspace, collection, bob):
    share_with(collection, bob, "editor")
    User.objects.filter(pk=bob.pk).update(is_active=False)
    bob.refresh_from_db()
    client.force_login(owner)
    request = client.get(detail_url(workspace, collection)).wsgi_request

    with pytest.raises(sharing.SharingError):
        sharing.transfer(collection, bob, request=request)

    collection.refresh_from_db()
    assert collection.workspace == workspace


def test_sharing_by_identifier_is_throttled(client, owner, workspace, collection):
    client.force_login(owner)

    codes = [
        post(client, "share_new", workspace, collection, identifier="nobody", role="viewer")
        for _ in range(throttle.SHARE.limit + 1)
    ]

    assert codes[-2].status_code == 302
    assert codes[-1].status_code == 429


def test_audit_entries_name_the_collection_by_id(client, owner, workspace, bob):
    collection = Collection.objects.create(workspace=workspace, name="Acme Corp advisories")
    client.force_login(owner)
    post(client, "share_new", workspace, collection, identifier="bob", role="viewer")
    row = CollectionShare.objects.get(user=bob)
    post(client, "share_role", workspace, collection, row.pk, role="editor")
    post(client, "collection_transfer", workspace, collection, share=row.pk)

    entries = AuditEntry.objects.filter(action__startswith="collection_")

    assert entries.count() == 3
    for entry in entries:
        assert "Acme" not in entry.target
        assert "Acme" not in str(entry.detail)
        assert str(collection.pk) in entry.target


def test_invalid_share_role_is_reported(client, owner, workspace, collection, bob):
    row = share_with(collection, bob, "viewer")
    client.force_login(owner)

    post(client, "share_role", workspace, collection, row.pk, role="owner")
    page = client.get(detail_url(workspace, collection))

    row.refresh_from_db()
    assert row.role == "viewer"
    assert [str(message) for message in page.context["messages"]]
