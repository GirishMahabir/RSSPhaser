import pytest
from django.contrib.auth import authenticate
from django.urls import reverse

from rssphaser.accounts.models import User

# Hash made with v1's bcrypt 4.1.3 (cost 4) for this 80-byte password. bcrypt 4.1.3 silently
# used only the first 72 bytes; bcrypt 5 refuses longer input.
V1_PASSWORD = "0123456789abcdef" * 5
V1_HASH = "$2b$04$1yFkB.eg/EcjVjst8xYb7OTe7.9GfWDBZUhivSKc0cUEcxgJjl5se"


@pytest.fixture
def v1_user(db):
    user = User.objects.create_user("legacy")
    user.password = "bcrypt$" + V1_HASH
    user.save()
    return user


def test_v1_hash_of_a_long_password_verifies(v1_user):
    assert len(V1_PASSWORD.encode()) == 80
    assert authenticate(username="legacy", password=V1_PASSWORD) == v1_user
    v1_user.refresh_from_db()
    assert v1_user.password.startswith("pbkdf2_sha256$")  # re-hashed after the first sign-in


def test_only_the_first_72_bytes_count_like_in_v1(v1_user):
    assert authenticate(username="legacy", password=V1_PASSWORD[:72] + "different tail") == v1_user


def test_wrong_long_password_is_refused(v1_user):
    assert authenticate(username="legacy", password="x" * 200) is None
    assert authenticate(username="legacy", password=V1_PASSWORD[:71]) is None


def test_allauth_login_accepts_a_long_v1_password(client, v1_user):
    response = client.post(reverse("account_login"), {"login": "legacy", "password": V1_PASSWORD})
    assert response.status_code == 302 and response["Location"] == "/"


def test_allauth_login_refuses_a_long_wrong_password_without_error(client, v1_user):
    response = client.post(reverse("account_login"), {"login": "legacy", "password": "y" * 200})
    assert response.status_code == 200
    assert "_auth_user_id" not in client.session


def test_admin_login_with_a_long_wrong_password_is_not_a_server_error(client, v1_user):
    v1_user.is_staff = True
    v1_user.save()
    response = client.post(
        "/admin/login/",
        {"username": "legacy", "password": "z" * 200, "next": "/admin/"},
    )
    assert response.status_code < 500
