import pytest


@pytest.fixture
def collections_on(db):
    """Switch the collections feature on, as an administrator does in the instance settings."""
    from rssphaser.core.models import InstanceSettings

    InstanceSettings.objects.update_or_create(pk=1, defaults={"collections_enabled": True})


@pytest.fixture
def owner(db):
    from rssphaser.accounts.models import User

    return User.objects.create_user("alice")


@pytest.fixture
def workspace(owner):
    return owner.personal_workspace


@pytest.fixture
def collection(workspace):
    from rssphaser.library.models import Collection

    return Collection.objects.create(workspace=workspace, name="Reading")
