import pytest


@pytest.fixture
def collections_on(db):
    """Switch the collections feature on, as an administrator does in the instance settings."""
    from rssphaser.core.models import InstanceSettings

    InstanceSettings.objects.update_or_create(pk=1, defaults={"collections_enabled": True})
