import pytest


@pytest.fixture
def owner(db):
    from rssphaser.accounts.models import User

    return User.objects.create_user("alice", email="alice@example.test")


@pytest.fixture
def workspace(owner):
    return owner.personal_workspace
