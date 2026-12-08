"""Changes made on the user admin's own pages are recorded like the dedicated actions."""

import pytest
from django.contrib.messages import get_messages
from django.urls import reverse

from rssphaser.accounts.models import User, Workspace
from rssphaser.accounts.tests.helpers import change_form
from rssphaser.core.audit import AuditAction
from rssphaser.core.models import AuditEntry
from rssphaser.feeds.models import FeedLink


@pytest.fixture
def mia(db):
    return User.objects.create_user("mia", "mia@example.org", "pw-long-enough-1")


def _entries(action):
    return list(AuditEntry.objects.filter(action=action))


def _post_change(client, user, **overrides):
    url = reverse("admin:accounts_user_change", args=[user.pk])
    return client.post(url, change_form(user, **overrides))


def test_unticking_active_deactivates_through_the_service(admin_client, admin_user, mia):
    workspace = Workspace.objects.create(kind="team", name="t", slug="t")
    link = FeedLink.objects.create(user=mia, workspace=workspace, label="l", token_hash="h" * 64)

    _post_change(admin_client, mia, is_active="")

    mia.refresh_from_db()
    link.refresh_from_db()
    assert mia.is_active is False
    assert link.revoked_at is not None
    [entry] = _entries(AuditAction.USER_DEACTIVATED)
    assert (entry.target, entry.actor) == ("mia", admin_user)


def test_ticking_active_reactivates_through_the_service(admin_client, admin_user, mia):
    mia.is_active = False
    mia.save()

    _post_change(admin_client, mia, is_active="on")

    mia.refresh_from_db()
    assert mia.is_active is True
    [entry] = _entries(AuditAction.USER_REACTIVATED)
    assert (entry.target, entry.actor) == ("mia", admin_user)


def test_an_edit_that_leaves_active_alone_records_no_status_change(admin_client, mia):
    _post_change(admin_client, mia, display_name="Mia")
    assert not _entries(AuditAction.USER_DEACTIVATED)
    assert not _entries(AuditAction.USER_REACTIVATED)
    assert not _entries(AuditAction.USER_ROLE_CHANGED)


def test_granting_staff_and_superuser_is_recorded_with_the_field_names(
    admin_client, admin_user, mia
):
    _post_change(admin_client, mia, is_staff="on", is_superuser="on")

    [entry] = _entries(AuditAction.USER_ROLE_CHANGED)
    assert (entry.target, entry.actor) == ("mia", admin_user)
    assert sorted(entry.detail["fields"]) == ["is_staff", "is_superuser"]


def test_removing_staff_is_recorded(admin_client, mia):
    mia.is_staff = True
    mia.save()

    _post_change(admin_client, mia, is_staff="")

    [entry] = _entries(AuditAction.USER_ROLE_CHANGED)
    assert entry.detail["fields"] == ["is_staff"]


def test_setting_a_password_in_the_admin_is_recorded(admin_client, admin_user, mia):
    url = reverse("admin:auth_user_password_change", args=[mia.pk])
    response = admin_client.post(
        url, {"password1": "a-new-long-password-9", "password2": "a-new-long-password-9"}
    )
    assert response.status_code == 302

    [entry] = _entries(AuditAction.PASSWORD_CHANGED)
    assert (entry.target, entry.actor) == ("mia", admin_user)
    assert "a-new-long-password-9" not in repr(vars(entry))


def test_deleting_a_user_is_recorded(admin_client, admin_user, mia):
    url = reverse("admin:accounts_user_delete", args=[mia.pk])
    admin_client.post(url, {"post": "yes"})

    [entry] = _entries(AuditAction.USER_DELETED)
    assert (entry.target, entry.actor) == ("mia", admin_user)


def test_bulk_deleting_users_records_each_one(admin_client, mia):
    other = User.objects.create_user("noah", "noah@example.org", "pw-long-enough-1")
    admin_client.post(
        reverse("admin:accounts_user_changelist"),
        {
            "action": "delete_selected",
            "_selected_action": [mia.pk, other.pk],
            "post": "yes",
        },
    )
    targets = sorted(entry.target for entry in _entries(AuditAction.USER_DELETED))
    assert targets == ["mia", "noah"]


def test_revocations_by_an_administrator_name_the_administrator(admin_client, admin_user, mia):
    workspace = Workspace.objects.create(kind="team", name="t", slug="t")
    FeedLink.objects.create(user=mia, workspace=workspace, label="l", token_hash="h" * 64)

    _post_change(admin_client, mia, is_active="")

    [entry] = _entries(AuditAction.FEED_LINK_REVOKED)
    assert entry.actor == admin_user
    assert entry.detail == {"owner": "mia"}


def test_deactivating_ends_the_users_sessions_for_good(admin_client, mia, client):
    client.force_login(mia)
    assert client.get(reverse("account_settings")).status_code == 200  # tracks the session

    _post_change(admin_client, mia, is_active="")
    _post_change(admin_client, mia, is_active="on")

    response = client.get(reverse("account_settings"))
    assert response.status_code == 302
    assert reverse("account_login") in response["Location"]


def test_admin_cannot_untick_own_active_box(admin_client, admin_user):
    response = _post_change(admin_client, admin_user, is_active="")

    admin_user.refresh_from_db()
    assert admin_user.is_active is True
    assert "cannot deactivate yourself" in " ".join(map(str, get_messages(response.wsgi_request)))
    assert not _entries(AuditAction.USER_DEACTIVATED)
