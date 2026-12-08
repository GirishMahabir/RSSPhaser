"""The account settings pages: hub, profile, email change, password, sessions."""

import re

import pytest
from allauth.account.models import EmailAddress
from django.core import mail
from django.test import Client
from django.urls import reverse

from rssphaser.accounts.models import User
from rssphaser.core.audit import AuditAction
from rssphaser.core.models import AuditEntry

PASSWORD = "a-long-test-password-1"
NEW_PASSWORD = "another-long-password-2"
CONFIRM_LINK = re.compile(r"http://testserver/accounts/confirm-email/\S+/")
# Anything the strict content security policy would block: a script without a src attribute, a
# style element, or a style attribute. The first alternative skips <script src=...>, which is fine.
INLINE = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>|<style|\sstyle=")


@pytest.fixture
def member(db):
    user = User.objects.create_user("mia", "mia@example.org", PASSWORD)
    EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=True)
    return user


@pytest.fixture
def signed_in(client, member):
    client.force_login(member)
    return client


def test_settings_hub_links_to_every_settings_page(signed_in):
    page = signed_in.get(reverse("account_settings")).content.decode()
    for name in (
        "profile",
        "account_email",
        "account_change_password",
        "mfa_index",
        "usersessions_list",
        "feed_settings",
    ):
        assert f'href="{reverse(name)}"' in page, name


def test_settings_pages_need_sign_in(client, db):
    for name in ("account_settings", "profile"):
        response = client.get(reverse(name))
        assert response.status_code == 302 and "/accounts/login/" in response["Location"]


def test_profile_updates_display_name_and_time_zone(signed_in, member):
    response = signed_in.post(
        reverse("profile"), {"display_name": "Mia Example", "time_zone": "Europe/Berlin"}
    )
    assert response.status_code == 302
    member.refresh_from_db()
    assert (member.display_name, member.time_zone) == ("Mia Example", "Europe/Berlin")


def test_invalid_time_zone_rejected(signed_in, member):
    response = signed_in.post(reverse("profile"), {"display_name": "Mia", "time_zone": "Mars/Base"})
    assert response.status_code == 200
    assert "time_zone" in response.context["form"].errors
    member.refresh_from_db()
    assert member.time_zone == "UTC"


def _request_email_change(client, address="new@example.org"):
    return client.post(reverse("account_email"), {"email": address, "action_add": ""})


def test_email_change_needs_confirmation_from_new_address(signed_in, member, settings):
    settings.EMAIL_CONFIGURED = True
    settings.ALLOWED_HOSTS = ["evil.example", "testserver"]
    response = signed_in.post(
        reverse("account_email"),
        {"email": "new@example.org", "action_add": ""},
        headers={"host": "evil.example"},
    )
    assert response.status_code == 302
    confirmation = next(m for m in mail.outbox if m.to == ["new@example.org"])
    link = CONFIRM_LINK.search(confirmation.body).group()
    assert "evil.example" not in confirmation.body

    member.refresh_from_db()
    assert EmailAddress.objects.get(user=member, primary=True).email == "mia@example.org"

    Client().post(link)
    primary = EmailAddress.objects.get(user=member, primary=True)
    assert (primary.email, primary.verified) == ("new@example.org", True)
    assert not EmailAddress.objects.filter(user=member, email="mia@example.org").exists()
    member.refresh_from_db()
    assert member.email == "new@example.org"  # what contacts and digests will read
    assert AuditEntry.objects.filter(action=AuditAction.EMAIL_CHANGED).exists()


def test_email_change_notifies_the_old_address(signed_in, member, settings):
    settings.EMAIL_CONFIGURED = True
    _request_email_change(signed_in)
    link = CONFIRM_LINK.search(next(m for m in mail.outbox if m.to == ["new@example.org"]).body)
    Client().post(link.group())
    assert any(m.to == ["mia@example.org"] for m in mail.outbox)


def test_signed_in_existing_users_with_and_without_an_address_row(client, db):
    verified = User.objects.create_user("vera", "vera@example.org", PASSWORD)
    EmailAddress.objects.create(user=verified, email=verified.email, primary=True, verified=True)
    User.objects.create_user("rowless", "rowless@example.org", PASSWORD)
    for login in ("vera", "rowless"):
        response = client.post(reverse("account_login"), {"login": login, "password": PASSWORD})
        assert response["Location"] == "/", login
        client.post(reverse("account_logout"))


def test_password_change_ends_other_sessions(member):
    here, elsewhere = Client(), Client()
    here.force_login(member)
    elsewhere.force_login(member)
    response = here.post(
        reverse("account_change_password"),
        {"oldpassword": PASSWORD, "password1": NEW_PASSWORD, "password2": NEW_PASSWORD},
    )
    assert response.status_code == 302
    assert here.get(reverse("account_settings")).status_code == 200
    assert elsewhere.get(reverse("account_settings")).status_code == 302
    assert AuditEntry.objects.filter(action=AuditAction.PASSWORD_CHANGED).exists()


def test_sessions_page_lists_and_ends_other_sessions(member):
    here, elsewhere = Client(), Client()
    for browser in (here, elsewhere):
        browser.post(reverse("account_login"), {"login": "mia", "password": PASSWORD})
    page = here.get(reverse("usersessions_list")).content.decode()
    assert page.count("<tr") >= 3  # header row and both sessions
    here.post(reverse("usersessions_list"))
    assert here.get(reverse("account_settings")).status_code == 200
    assert elsewhere.get(reverse("account_settings")).status_code == 302


def test_the_session_list_shows_only_the_signed_in_users_own_sessions(member, db):
    User.objects.create_user("noah", "noah@example.org", PASSWORD)
    mine, theirs = Client(), Client()
    mine.post(
        reverse("account_login"),
        {"login": "mia", "password": PASSWORD},
        REMOTE_ADDR="198.51.100.1",
    )
    theirs.post(
        reverse("account_login"),
        {"login": "noah", "password": PASSWORD},
        REMOTE_ADDR="198.51.100.2",
    )

    page = mine.get(reverse("usersessions_list"), REMOTE_ADDR="198.51.100.1").content.decode()
    assert "198.51.100.1" in page and "198.51.100.2" not in page

    mine.post(reverse("usersessions_list"), REMOTE_ADDR="198.51.100.1")  # end my other sessions
    assert theirs.get(reverse("account_settings"), REMOTE_ADDR="198.51.100.2").status_code == 200


def test_staff_without_a_passed_code_cannot_reach_the_settings_pages(client, db):
    staff = User.objects.create_user("sam", "sam@example.org", PASSWORD, is_staff=True)
    client.force_login(staff)
    for name in ("account_settings", "profile", "usersessions_list", "account_email"):
        response = client.get(reverse(name))
        assert response["Location"] == reverse("mfa_activate_totp"), name


def test_settings_pages_have_no_inline_script_or_style(signed_in):
    pages = (
        "account_settings",
        "profile",
        "account_email",
        "account_change_password",
        "mfa_index",
        "usersessions_list",
        "feed_settings",
    )
    for name in pages:
        response = signed_in.get(reverse(name))
        assert response.status_code == 200, name
        assert not INLINE.search(response.content.decode()), name


def test_email_change_page_shows_a_pending_address_without_inline_style(signed_in):
    _request_email_change(signed_in)
    page = signed_in.get(reverse("account_email")).content.decode()
    assert "new@example.org" in page and not INLINE.search(page)


def test_the_email_confirmation_page_has_no_inline_script_or_style(signed_in, settings):
    settings.EMAIL_CONFIGURED = True
    _request_email_change(signed_in)
    confirmation = next(m for m in mail.outbox if m.to == ["new@example.org"])
    link = CONFIRM_LINK.search(confirmation.body).group()

    response = Client().get(link)

    assert response.status_code == 200
    assert not INLINE.search(response.content.decode())


def test_the_authenticator_setup_page_has_no_inline_script_or_style(client, member):
    # The page first asks to confirm the password, then lets the user through.
    client.post(reverse("account_login"), {"login": "mia", "password": PASSWORD})
    asked = client.get(reverse("mfa_activate_totp"))
    client.post(asked["Location"], {"password": PASSWORD})

    response = client.get(reverse("mfa_activate_totp"))

    assert response.status_code == 200
    assert not INLINE.search(response.content.decode())
