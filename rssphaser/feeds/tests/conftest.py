import pytest


@pytest.fixture
def user(db):
    from rssphaser.accounts.models import User

    return User.objects.create_user("alice")


@pytest.fixture
def workspace(user):
    return user.personal_workspace


@pytest.fixture
def source(db):
    from rssphaser.sources.models import Source

    return Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)
