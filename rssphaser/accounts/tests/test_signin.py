from django.urls import reverse

from rssphaser.accounts.models import User


def _user(db):
    return User.objects.create_user(
        "erin", email="erin@example.org", password="long-test-password-1"
    )


def test_signin_with_username_and_with_email(client, db):
    _user(db)
    for login in ("erin", "erin@example.org"):
        response = client.post(
            reverse("account_login"), {"login": login, "password": "long-test-password-1"}
        )
        assert response.status_code == 302
        assert response["Location"] == "/"
        client.post(reverse("account_logout"))


def test_signup_is_closed(client, db):
    response = client.get(reverse("account_signup"))
    assert "account/signup_closed.html" in [t.name for t in response.templates]


def test_logout_requires_post(client, db):
    _user(db)
    client.login(username="erin", password="long-test-password-1")
    client.get(reverse("account_logout"))
    assert "_auth_user_id" in client.session
    client.post(reverse("account_logout"))
    assert "_auth_user_id" not in client.session


def test_login_page_uses_project_layout(client, db):
    assert b"/static/css/app.css" in client.get(reverse("account_login")).content


def test_admin_login_redirects_to_the_allauth_sign_in(client, db):
    response = client.get("/admin/login/?next=/admin/accounts/user/")
    assert response.status_code == 302
    assert response["Location"] == reverse("account_login") + "?next=%2Fadmin%2Faccounts%2Fuser%2F"


def test_admin_login_refuses_signed_in_non_staff(client, db):
    user = _user(db)
    client.force_login(user)
    assert client.get("/admin/login/").status_code == 403


def test_admin_login_form_cannot_be_posted_to_around_allauth(client, db):
    User.objects.create_superuser("boss", password="long-test-password-2")
    response = client.post(
        "/admin/login/", {"username": "boss", "password": "long-test-password-2"}
    )
    assert response.status_code == 302 and "_auth_user_id" not in client.session


def _sign_in_through_a_proxy(client, settings):
    settings.TRUST_PROXY_HEADERS = True
    return client.post(
        reverse("account_login"),
        {"login": "erin", "password": "long-test-password-1"},
        REMOTE_ADDR="172.18.0.1",
        HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.9",
    )


def test_session_list_records_the_address_the_proxy_appended(client, db, settings):
    from allauth.usersessions.models import UserSession

    _user(db)
    _sign_in_through_a_proxy(client, settings)
    assert UserSession.objects.get().ip == "203.0.113.9"


def test_allauth_rate_limit_counts_the_client_not_the_proxy(client, db, settings):
    _user(db)
    settings.TRUST_PROXY_HEADERS = True
    settings.ACCOUNT_RATE_LIMITS = {"login_failed": "2/m/ip"}
    for visitor in ("203.0.113.1", "203.0.113.2", "203.0.113.3"):
        client.post(
            reverse("account_login"),
            {"login": "nobody", "password": "wrong-password-1"},
            REMOTE_ADDR="172.18.0.1",
            HTTP_X_FORWARDED_FOR=visitor,
        )
    # Three different visitors behind one proxy: a fourth is not locked out with them.
    response = client.post(
        reverse("account_login"),
        {"login": "erin", "password": "long-test-password-1"},
        REMOTE_ADDR="172.18.0.1",
        HTTP_X_FORWARDED_FOR="203.0.113.4",
    )
    assert response.status_code == 302
