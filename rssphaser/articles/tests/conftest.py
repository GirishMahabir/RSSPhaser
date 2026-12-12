import pytest


@pytest.fixture
def user(db):
    from rssphaser.accounts.models import User

    return User.objects.create_user("alice")


@pytest.fixture
def workspace(user):
    return user.personal_workspace


@pytest.fixture
def logged_in(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def subscription(workspace):
    from rssphaser.sources.models import Source, Subscription

    source = Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)
    return Subscription.objects.create(workspace=workspace, source=source, label="Wire")
