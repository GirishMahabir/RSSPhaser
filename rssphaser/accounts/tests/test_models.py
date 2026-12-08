import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from rssphaser.accounts.models import User, Workspace, validate_time_zone


def test_email_key_is_case_insensitive_unique(db):
    User.objects.create_user("erin", email="Erin@Example.org")
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create_user("erin2", email="erin@example.ORG")


def test_users_without_email_coexist(db):
    User.objects.create_user("f1")
    User.objects.create_user("f2")
    assert set(User.objects.values_list("email_key", flat=True)) == {None}


def test_time_zone_validation():
    validate_time_zone("Europe/Paris")
    with pytest.raises(ValidationError):
        validate_time_zone("Mars/Olympus")


def test_personal_workspace_requires_owner(db):
    with pytest.raises(IntegrityError), transaction.atomic():
        Workspace.objects.create(kind="personal", name="x", slug="x")


def test_username_is_case_insensitive_unique(db):
    User.objects.create_user("Ann")
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create_user("ann")


def test_natural_key_lookup_ignores_case(db):
    user = User.objects.create_user("alice")
    assert User.objects.get_by_natural_key("ALICE") == user


def test_keys_follow_username_and_email_changes(db):
    user = User.objects.create_user("Gina", email="Gina@Example.org")
    assert (user.username_key, user.email_key) == ("gina", "gina@example.org")
    user.username = "Gina2"
    user.email = "G2@Example.org"
    user.save()
    user.refresh_from_db()
    assert (user.username_key, user.email_key) == ("gina2", "g2@example.org")


def test_keys_follow_update_fields_saves(db):
    user = User.objects.create_user("Hal", email="Hal@Example.org")
    user.username = "Hal2"
    user.save(update_fields=["username"])
    user.refresh_from_db()
    assert user.username_key == "hal2"
    user.email = "H2@Example.org"
    user.save(update_fields=["email"])
    user.refresh_from_db()
    assert user.email_key == "h2@example.org"


def test_usernames_differing_only_by_accent_coexist(db):
    User.objects.create_user("jose")
    User.objects.create_user("josé")
    assert User.objects.count() == 2


def test_emails_differing_only_by_accent_coexist(db):
    User.objects.create_user("u1", email="jose@example.org")
    User.objects.create_user("u2", email="josé@example.org")
    assert User.objects.count() == 2


def test_only_owners_and_admins_manage_a_workspace():
    from rssphaser.accounts.models import WorkspaceMember

    assert set(WorkspaceMember.MANAGER_ROLES) == {"owner", "admin"}
