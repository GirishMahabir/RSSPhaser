"""The shared sign-in code helper must survive the 30-second boundary of authenticator codes."""

import time

import pytest

PERIOD = 30
BOUNDARY = 1_800_000_000  # a multiple of PERIOD


class FakeClock:
    """A clock the test moves by hand; sleeping moves it too, without waiting."""

    def __init__(self, now: float):
        self.now = now

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock(monkeypatch):
    fake = FakeClock(BOUNDARY - 0.5)
    monkeypatch.setattr(time, "time", fake.time)
    monkeypatch.setattr(time, "sleep", fake.sleep)
    return fake


def test_code_made_just_before_a_period_ends_is_still_accepted_after_it(
    clock, totp_for, totp_code, django_user_model
):
    from allauth.mfa.totp.internal.auth import validate_totp_code

    user = django_user_model.objects.create_user(username="sam", password="x")
    secret = totp_for(user)
    code = totp_code(secret)
    clock.sleep(1)  # the request reaches allauth a moment later, as on a slow machine

    assert validate_totp_code(secret, code)
