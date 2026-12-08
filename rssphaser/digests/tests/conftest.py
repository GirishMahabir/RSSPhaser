import pytest


@pytest.fixture
def digests_on(db):
    """Switch collections and digests on, as an administrator does in the instance settings."""
    from rssphaser.core.models import InstanceSettings

    InstanceSettings.objects.update_or_create(
        pk=1, defaults={"collections_enabled": True, "digests_enabled": True}
    )
