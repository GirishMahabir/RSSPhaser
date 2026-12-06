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
