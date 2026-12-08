"""Shared by the account tests."""


def change_form(user, **overrides):
    data = {
        "username": user.username,
        "email": user.email,
        "password": user.password,
        "is_active": "on",
        "date_joined_0": "2026-01-01",
        "date_joined_1": "00:00:00",
        "display_name": "",
        "time_zone": "UTC",
    }
    return {**data, **overrides}
