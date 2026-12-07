"""Fixtures shared by the v2 test suite.

pytest loads this file before the root conftest sets Django up, so models are imported inside
the fixtures.
"""

import pytest


@pytest.fixture
def totp_for(db):
    """Give a user an authenticator app; returns its secret, so tests can compute codes."""
    from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret

    def activate(user) -> str:
        secret = generate_totp_secret()
        TOTP.activate(user, secret)
        return secret

    return activate


@pytest.fixture
def totp_code():
    """Returns a function giving the code an authenticator app shows right now for a secret."""
    from allauth.mfa.totp.internal.auth import (
        format_hotp_value,
        hotp_value,
        yield_hotp_counters_from_time,
    )

    def code(secret: str) -> str:
        counter = next(yield_hotp_counters_from_time())
        return format_hotp_value(hotp_value(secret, counter))

    return code


@pytest.fixture
def admin_user(admin_user, totp_for):
    """pytest-django's administrator, with the second factor every administrator must have."""
    totp_for(admin_user)
    return admin_user
