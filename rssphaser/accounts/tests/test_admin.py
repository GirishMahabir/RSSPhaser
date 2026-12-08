import pytest
from allauth.account.models import EmailAddress
from allauth.account.utils import filter_users_by_email
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from rssphaser.accounts.models import User, Workspace, WorkspaceMember
from rssphaser.accounts.services import store_verified_email
from rssphaser.accounts.tests.helpers import change_form as _change_form
from rssphaser.core.audit import AuditAction
from rssphaser.core.models import AuditEntry
from rssphaser.digests.models import Digest
from rssphaser.library.models import Collection


def test_admin_lists_users_and_workspaces(admin_client):
    assert admin_client.get("/admin/accounts/user/").status_code == 200
    assert admin_client.get("/admin/accounts/workspace/").status_code == 200


def test_workspace_add_page_is_not_available(admin_client):
    assert admin_client.get("/admin/accounts/workspace/add/").status_code == 403


def _user_form(**overrides):
    return {"username": "newbie", "email": "newbie@example.org", **overrides}


def _team_workspace(slug="team"):
    return Workspace.objects.create(kind="team", name=slug, slug=slug)


def _membership_post(workspace, membership, new_user):
    """A change-form POST that deletes `membership` and adds `new_user` as a member."""
    prefix = "memberships"
    return {
        "name": workspace.name,
        "slug": workspace.slug,
        "accent_color": workspace.accent_color,
        f"{prefix}-TOTAL_FORMS": "2",
        f"{prefix}-INITIAL_FORMS": "1",
        f"{prefix}-MIN_NUM_FORMS": "0",
        f"{prefix}-MAX_NUM_FORMS": "1000",
        f"{prefix}-0-id": str(membership.pk),
        f"{prefix}-0-workspace": str(workspace.pk),
        f"{prefix}-0-user": str(membership.user_id),
        f"{prefix}-0-role": membership.role,
        f"{prefix}-0-DELETE": "on",
        f"{prefix}-1-workspace": str(workspace.pk),
        f"{prefix}-1-user": str(new_user.pk),
        f"{prefix}-1-role": "member",
    }


def test_membership_inline_is_read_only_for_personal_workspaces(admin_client, django_user_model):
    owner = django_user_model.objects.create_user("owner1")
    other = django_user_model.objects.create_user("other1")
    workspace = owner.personal_workspace
    url = reverse("admin:accounts_workspace_change", args=[workspace.pk])
    data = _membership_post(workspace, workspace.memberships.get(), other)
    admin_client.post(url, data)
    assert list(workspace.memberships.values_list("user_id", "role")) == [(owner.pk, "owner")]
    html = admin_client.get(url).content.decode()
    assert 'name="memberships-0-DELETE"' not in html
    assert 'name="memberships-1-user"' not in html


def test_membership_inline_stays_editable_for_team_workspaces(admin_client, django_user_model):
    member = django_user_model.objects.create_user("member1")
    newcomer = django_user_model.objects.create_user("newcomer")
    workspace = _team_workspace()
    membership = WorkspaceMember.objects.create(workspace=workspace, user=member)
    url = reverse("admin:accounts_workspace_change", args=[workspace.pk])
    assert 'name="memberships-0-DELETE"' in admin_client.get(url).content.decode()
    admin_client.post(url, _membership_post(workspace, membership, newcomer))
    assert list(workspace.memberships.values_list("user_id", flat=True)) == [newcomer.pk]


def test_admin_cannot_delete_personal_workspace(admin_client, django_user_model):
    user = django_user_model.objects.create_user("owner2")
    url = reverse("admin:accounts_workspace_delete", args=[user.personal_workspace.pk])
    assert admin_client.get(url).status_code == 403
    assert admin_client.post(url, {"post": "yes"}).status_code == 403
    assert Workspace.objects.filter(personal_owner=user).exists()


def test_admin_can_delete_team_workspace(admin_client):
    workspace = _team_workspace()
    url = reverse("admin:accounts_workspace_delete", args=[workspace.pk])
    assert admin_client.post(url, {"post": "yes"}).status_code == 302
    assert not Workspace.objects.filter(pk=workspace.pk).exists()


def test_workspace_admin_has_no_bulk_delete(admin_client):
    team = _team_workspace()
    html = admin_client.get(reverse("admin:accounts_workspace_changelist")).content.decode()
    assert str(team) in html
    assert 'value="delete_selected"' not in html
    # The user list has none either, for its own reason: see test_user_list_has_no_bulk_delete.


def test_admin_deletes_user_together_with_personal_workspace(admin_client, django_user_model):
    user = django_user_model.objects.create_user("goner")
    url = reverse("admin:accounts_user_delete", args=[user.pk])
    assert admin_client.post(url, {"post": "yes"}).status_code == 302
    assert not User.objects.filter(pk=user.pk).exists()
    assert not Workspace.objects.filter(personal_owner_id=user.pk).exists()


def test_admin_add_user_creates_one_workspace_and_owner_membership(admin_client, settings):
    settings.EMAIL_CONFIGURED = True
    r = admin_client.post(reverse("admin:accounts_user_add"), _user_form())
    assert r.status_code == 302
    user = User.objects.get(username="newbie")
    assert Workspace.objects.filter(personal_owner=user).count() == 1
    memberships = WorkspaceMember.objects.filter(user=user)
    assert [(m.workspace_id, m.role) for m in memberships] == [
        (user.personal_workspace.pk, "owner")
    ]


@pytest.mark.parametrize("clash", ["Taken", "taken", "TAKEN"])
def test_admin_add_form_rejects_username_clash_by_key(admin_client, django_user_model, clash):
    django_user_model.objects.create_user("Taken")
    r = admin_client.post(reverse("admin:accounts_user_add"), _user_form(username=clash))
    assert r.status_code == 200
    assert "already exists" in r.content.decode()
    assert User.objects.filter(username_key="taken").count() == 1


def test_admin_add_form_rejects_email_clash_by_key(admin_client, django_user_model):
    django_user_model.objects.create_user("holder", email="Held@Example.org")
    r = admin_client.post(reverse("admin:accounts_user_add"), _user_form(email="HELD@example.org"))
    assert r.status_code == 200
    assert "already exists" in r.content.decode()
    assert not User.objects.filter(username="newbie").exists()


def test_admin_change_form_rejects_email_clash_by_key(admin_client, django_user_model):
    django_user_model.objects.create_user("holder", email="held@example.org")
    user = django_user_model.objects.create_user("editme", email="editme@example.org")
    url = reverse("admin:accounts_user_change", args=[user.pk])
    r = admin_client.post(url, _change_form(user, email="Held@EXAMPLE.org"))
    assert r.status_code == 200
    assert "already exists" in r.content.decode()
    user.refresh_from_db()
    assert user.email == "editme@example.org"


def test_admin_change_form_rejects_username_clash_by_key(admin_client, django_user_model):
    django_user_model.objects.create_user("Holder")
    user = django_user_model.objects.create_user("editme")
    url = reverse("admin:accounts_user_change", args=[user.pk])
    r = admin_client.post(url, _change_form(user, username="HOLDER"))
    assert r.status_code == 200
    assert "already exists" in r.content.decode()


def test_admin_change_form_allows_keeping_or_recasing_own_values(admin_client, django_user_model):
    user = django_user_model.objects.create_user("Editme", email="editme@example.org")
    url = reverse("admin:accounts_user_change", args=[user.pk])
    r = admin_client.post(url, _change_form(user, username="EDITME", email="Editme@Example.org"))
    assert r.status_code == 302
    user.refresh_from_db()
    assert (user.username, user.username_key, user.email_key) == (
        "EDITME",
        "editme",
        "editme@example.org",
    )


def test_admin_deletes_user_whose_workspace_has_events(admin_client, django_user_model):
    from rssphaser.core.models import Event
    from rssphaser.core.services import record_event

    user = django_user_model.objects.create_user("eventful")
    workspace = Workspace.objects.get(personal_owner_id=user.pk)
    record_event("article.matched", workspace=workspace)
    url = reverse("admin:accounts_user_delete", args=[user.pk])
    page = admin_client.get(url)
    assert page.status_code == 200
    assert "Cannot delete" not in page.content.decode()
    assert admin_client.post(url, {"post": "yes"}).status_code == 302
    assert not User.objects.filter(pk=user.pk).exists()
    assert not Workspace.objects.filter(pk=workspace.pk).exists()
    assert not Event.objects.exists()


def test_admin_email_change_replaces_the_verified_address(admin_client, django_user_model, client):
    user = django_user_model.objects.create_user(
        "movee", email="old@example.org", password="long-test-password-1"
    )
    store_verified_email(user)
    url = reverse("admin:accounts_user_change", args=[user.pk])
    response = admin_client.post(url, _change_form(user, email="new@example.org"))
    assert response.status_code == 302

    [address] = EmailAddress.objects.filter(user=user)
    assert (address.email, address.verified, address.primary) == ("new@example.org", True, True)
    assert filter_users_by_email("old@example.org") == []
    assert filter_users_by_email("new@example.org") == [user]
    signed_in = client.post(
        reverse("account_login"), {"login": "old@example.org", "password": "long-test-password-1"}
    )
    assert signed_in.status_code == 200 and "_auth_user_id" not in client.session


def test_admin_email_change_keeps_the_users_other_addresses(admin_client, django_user_model):
    user = django_user_model.objects.create_user("movee", email="old@example.org")
    store_verified_email(user)
    EmailAddress.objects.create(user=user, email="spare@example.org", verified=True)
    url = reverse("admin:accounts_user_change", args=[user.pk])
    admin_client.post(url, _change_form(user, email="new@example.org"))
    addresses = EmailAddress.objects.filter(user=user)
    assert sorted(a.email for a in addresses) == ["new@example.org", "spare@example.org"]
    assert addresses.get(primary=True).email == "new@example.org"


def test_admin_edit_without_email_change_leaves_addresses_alone(admin_client, django_user_model):
    user = django_user_model.objects.create_user("stay", email="stay@example.org")
    EmailAddress.objects.create(user=user, email="stay@example.org", verified=False, primary=True)
    url = reverse("admin:accounts_user_change", args=[user.pk])
    admin_client.post(url, _change_form(user, display_name="Stay"))
    [address] = EmailAddress.objects.filter(user=user)
    assert not address.verified


def test_admin_change_form_rejects_an_email_another_user_holds_as_an_address_row(
    admin_client, django_user_model
):
    holder = django_user_model.objects.create_user("holder", email="holder@example.org")
    EmailAddress.objects.create(user=holder, email="spare@example.org", verified=True)
    user = django_user_model.objects.create_user("editme", email="editme@example.org")
    url = reverse("admin:accounts_user_change", args=[user.pk])
    response = admin_client.post(url, _change_form(user, email="Spare@Example.org"))
    assert response.status_code == 200
    assert "email" in response.context["adminform"].form.errors
    user.refresh_from_db()
    assert user.email == "editme@example.org"


def _owning_collections(user, count=2):
    for number in range(count):
        Collection.objects.create(workspace=user.personal_workspace, name=f"C{number}")


def test_user_owning_collections_cannot_be_deleted(admin_client, django_user_model):
    user = django_user_model.objects.create_user("keeper")
    _owning_collections(user)
    delete_url = reverse("admin:accounts_user_delete", args=[user.pk])

    assert admin_client.get(delete_url).status_code == 403
    assert admin_client.post(delete_url, {"post": "yes"}).status_code == 403
    assert User.objects.filter(pk=user.pk).exists()
    change = admin_client.get(reverse("admin:accounts_user_change", args=[user.pk]))
    assert "2 collections before deleting the account" in change.content.decode()


def test_user_owning_digests_cannot_be_deleted(admin_client, django_user_model):
    user = django_user_model.objects.create_user("sender")
    Digest.objects.create(workspace=user.personal_workspace, name="Weekly", subject="Weekly")
    delete_url = reverse("admin:accounts_user_delete", args=[user.pk])

    assert admin_client.get(delete_url).status_code == 403
    assert User.objects.filter(pk=user.pk).exists()
    change = admin_client.get(reverse("admin:accounts_user_change", args=[user.pk]))
    text = change.content.decode()
    assert "Transfer or delete this user&#x27;s 1 digest before deleting the account" in text


def test_notice_names_collections_and_digests_in_the_right_plural(admin_client, django_user_model):
    user = django_user_model.objects.create_user("both")
    _owning_collections(user, count=1)
    for name in ("A", "B"):
        Digest.objects.create(workspace=user.personal_workspace, name=name, subject=name)
    change = admin_client.get(reverse("admin:accounts_user_change", args=[user.pk]))
    assert "1 collection and 2 digests before deleting the account" in change.content.decode()


def test_user_without_collections_still_deletable(admin_client, django_user_model):
    user = django_user_model.objects.create_user("lightfoot")
    delete_url = reverse("admin:accounts_user_delete", args=[user.pk])
    assert admin_client.get(delete_url).status_code == 200
    change = admin_client.get(reverse("admin:accounts_user_change", args=[user.pk]))
    assert "Transfer or delete" not in change.content.decode()


def test_user_list_has_no_bulk_delete(admin_client):
    users = admin_client.get(reverse("admin:accounts_user_changelist")).content.decode()
    assert 'value="delete_selected"' not in users


def test_change_page_counts_owned_collections_once(admin_client, django_user_model):
    user = django_user_model.objects.create_user("keeper")
    _owning_collections(user)

    with CaptureQueriesContext(connection) as queries:
        admin_client.get(reverse("admin:accounts_user_change", args=[user.pk]))

    counts = [query for query in queries if "library_collection" in query["sql"]]
    assert len(counts) == 1


def _workspace_form(workspace, **overrides):
    """A change-form POST that keeps the workspace as it is (it has no members)."""
    data = {
        "name": workspace.name,
        "slug": workspace.slug,
        "accent_color": workspace.accent_color,
        "memberships-TOTAL_FORMS": "0",
        "memberships-INITIAL_FORMS": "0",
        "memberships-MIN_NUM_FORMS": "0",
        "memberships-MAX_NUM_FORMS": "1000",
    }
    return {**data, **overrides}


def test_pausing_a_workspace_is_audited_with_the_new_state(admin_client):
    workspace = _team_workspace("paused")
    url = reverse("admin:accounts_workspace_change", args=[workspace.pk])

    admin_client.post(url, _workspace_form(workspace, digests_paused="on"))
    admin_client.post(url, _workspace_form(workspace))

    entries = AuditEntry.objects.filter(action=AuditAction.WORKSPACE_SENDING_PAUSED)
    assert [(entry.target, entry.detail) for entry in entries.order_by("pk")] == [
        (f"workspace:{workspace.pk}", {"paused": True}),
        (f"workspace:{workspace.pk}", {"paused": False}),
    ]
    assert entries.first().workspace == workspace


def test_saving_a_workspace_without_touching_the_pause_is_not_audited(admin_client):
    workspace = _team_workspace("untouched")
    url = reverse("admin:accounts_workspace_change", args=[workspace.pk])

    admin_client.post(url, _workspace_form(workspace, name="Renamed"))

    assert not AuditEntry.objects.filter(action=AuditAction.WORKSPACE_SENDING_PAUSED).exists()
