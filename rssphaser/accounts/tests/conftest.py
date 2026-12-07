import pytest


@pytest.fixture(autouse=True)
def public_base_url(settings):
    """Emailed links start with PUBLIC_BASE_URL, which CI sets to its own value."""
    settings.PUBLIC_BASE_URL = "http://testserver"
