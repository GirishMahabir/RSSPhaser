"""Fixtures shared by the v2 test suite.

pytest loads this file before the root conftest sets Django up, so models are imported inside
the fixtures.
"""

import time

import pytest

# A code made with less than this left in its period can expire before the request that carries
# it is checked.
SAFE_SECONDS_LEFT = 2
# Sleeping exactly to the boundary could wake up just before it; this lands safely after it.
BOUNDARY_MARGIN_SECONDS = 0.1


@pytest.fixture
def totp_for(db):
    """Give a user an authenticator app; returns its secret, so tests can compute codes."""
    from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret

    def activate(user) -> str:
        secret = generate_totp_secret()
        TOTP.activate(user, secret)
        return secret

    return activate


def _wait_for_fresh_totp_period() -> None:
    """Sleep into the next period when the current one is nearly over.

    allauth accepts only the code of the period it checks in (MFA_TOTP_TOLERANCE is 0, as in
    production). A code made just before a boundary and posted just after it is refused, which
    made the first, slowest test of a run fail now and then.
    """
    from allauth.mfa import app_settings

    period = app_settings.TOTP_PERIOD
    seconds_left = period - time.time() % period
    if seconds_left < SAFE_SECONDS_LEFT:
        time.sleep(seconds_left + BOUNDARY_MARGIN_SECONDS)


@pytest.fixture
def totp_code():
    """Returns a function giving the code an authenticator app shows right now for a secret."""
    from allauth.mfa.totp.internal.auth import (
        format_hotp_value,
        hotp_value,
        yield_hotp_counters_from_time,
    )

    def code(secret: str) -> str:
        _wait_for_fresh_totp_period()
        counter = next(yield_hotp_counters_from_time())
        return format_hotp_value(hotp_value(secret, counter))

    return code


@pytest.fixture
def pass_second_factor(totp_code):
    """Returns a function that enters the user's current app code on allauth's code page, as
    a signed-in session does before the second-factor rule lets it through."""
    from allauth.mfa.models import Authenticator
    from allauth.mfa.utils import decrypt
    from django.urls import reverse

    def enter_code(client, user):
        totp = Authenticator.objects.get(user=user, type=Authenticator.Type.TOTP)
        code = totp_code(decrypt(totp.data["secret"]))
        response = client.post(reverse("mfa_reauthenticate"), {"code": code})
        if response.status_code != 302:
            pytest.fail("allauth refused the second-factor code")

    return enter_code


@pytest.fixture
def admin_user(admin_user, totp_for):
    """pytest-django's administrator, with the second factor every administrator must have."""
    totp_for(admin_user)
    return admin_user


@pytest.fixture
def admin_client(admin_client, admin_user, pass_second_factor):
    """pytest-django's signed-in administrator, whose session has passed the second factor."""
    pass_second_factor(admin_client, admin_user)
    return admin_client


@pytest.fixture
def digests_on(db):
    """Switch collections and digests on, as an administrator does in the instance settings."""
    from rssphaser.core.models import InstanceSettings

    InstanceSettings.objects.update_or_create(
        pk=1, defaults={"collections_enabled": True, "digests_enabled": True}
    )
