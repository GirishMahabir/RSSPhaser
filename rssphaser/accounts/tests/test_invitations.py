import re
from datetime import timedelta
from unittest import mock
from urllib.parse import urlsplit

import pytest
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.invitations import invite_user
from rssphaser.accounts.models import User
from rssphaser.core.models import AuditEntry

GOOD_PASSWORD = "a-long-invited-password-1"
LINK_PATTERN = re.compile(r"http://testserver/accounts/password/reset/key/\S+")


@pytest.fixture
def inviter(db, django_user_model):
    return django_user_model.objects.create_superuser("boss", "boss@example.org", "boss-password-1")


@pytest.fixture
def email_on(settings):
    settings.EMAIL_CONFIGURED = True


def _invite_form(**overrides):
    return {"username": "newbie", "email": "newbie@example.org", **overrides}


def _post_invite(client, **overrides):
    return client.post(reverse("admin:accounts_user_add"), _invite_form(**overrides))


def _path(link):
    return urlsplit(link).path


def _set_password(client, link, password=GOOD_PASSWORD):
    """Open the emailed link, then submit allauth's set-a-new-password form."""
    landing = client.get(_path(link), follow=True)
    form_url = landing.redirect_chain[-1][0] if landing.redirect_chain else _path(link)
    return client.post(form_url, {"password1": password, "password2": password})


def test_invite_creates_user_without_usable_password_and_workspace(inviter):
    invitation = invite_user(username="Newbie", email="newbie@example.org", invited_by=inviter)
    user = User.objects.get(username="Newbie")
    assert invitation.user == user
    assert user.is_active and not user.is_staff
    assert not user.has_usable_password()
    assert user.personal_workspace.memberships.get().role == "owner"
    entry = AuditEntry.objects.get(action="user_invited")
    assert (entry.actor, entry.target) == (inviter, "Newbie")


def test_invitation_email_uses_public_base_url(admin_client, email_on, settings):
    settings.ALLOWED_HOSTS = ["evil.example", "testserver"]
    response = admin_client.post(
        reverse("admin:accounts_user_add"), _invite_form(), headers={"host": "evil.example"}
    )
    assert response.status_code == 302
    assert response["Location"] == reverse(
        "admin:accounts_user_change", args=[User.objects.get(username="newbie").pk]
    )
    message = mail.outbox[0]
    assert message.to == ["newbie@example.org"]
    assert message.subject == "[RSSPhaser] You have been invited to RSSPhaser"
    assert "evil.example" not in message.body
    assert LINK_PATTERN.search(message.body)
    html = message.alternatives[0].content
    assert LINK_PATTERN.search(html) and "evil.example" not in html


def test_invitation_email_names_the_inviter_and_the_validity(inviter, email_on):
    invite_user(username="newbie", email="newbie@example.org", invited_by=inviter)
    body = mail.outbox[0].body
    assert "boss" in body and "3 days" in body


def test_link_shown_once_when_email_not_configured(admin_client, settings):
    settings.EMAIL_CONFIGURED = False
    response = _post_invite(admin_client)
    assert response.status_code == 200
    assert mail.outbox == []
    page = response.content.decode()
    link = LINK_PATTERN.search(page).group()
    assert "only once" in page
    user = User.objects.get(username="newbie")
    change_page = admin_client.get(reverse("admin:accounts_user_change", args=[user.pk]))
    assert link not in change_page.content.decode()


def test_invitation_link_single_use_and_expiry(inviter, client, settings):
    settings.EMAIL_CONFIGURED = False
    invitation = invite_user(username="newbie", email="newbie@example.org", invited_by=inviter)
    user = invitation.user
    assert _set_password(client, invitation.link).status_code == 302
    user.refresh_from_db()
    assert user.check_password(GOOD_PASSWORD)
    # The same link again: the password it was made for has changed.
    again = client.get(_path(invitation.link), follow=True)
    assert again.context["token_fail"] is True


def test_expired_invitation_link_is_refused(inviter, client, settings):
    settings.EMAIL_CONFIGURED = False
    invitation = invite_user(username="newbie", email="newbie@example.org", invited_by=inviter)
    later = timezone.now() + timedelta(days=3, minutes=1)
    # Django's token generator works with naive datetimes.
    with mock.patch.object(
        PasswordResetTokenGenerator, "_now", return_value=later.replace(tzinfo=None)
    ):
        response = client.get(_path(invitation.link), follow=True)
    assert response.context["token_fail"] is True
    invitation.user.refresh_from_db()
    assert not invitation.user.has_usable_password()


def test_password_reset_email_uses_public_base_url(client, db, django_user_model, settings):
    settings.ALLOWED_HOSTS = ["evil.example", "testserver"]
    django_user_model.objects.create_user("erin", "erin@example.org", "long-test-password-1")
    client.post(
        reverse("account_reset_password"),
        {"email": "erin@example.org"},
        headers={"host": "evil.example"},
    )
    body = mail.outbox[0].body
    assert LINK_PATTERN.search(body)
    assert "evil.example" not in body
    assert mail.outbox[0].subject.startswith("[RSSPhaser] ")


def test_username_whose_key_does_not_fit_is_refused_by_the_invite_form(admin_client):
    # Case folding can lengthen a value ("ß" becomes "ss"), so a value that fits its own column
    # can still overflow the key column.
    response = _post_invite(admin_client, username="ß" * 80)
    assert response.status_code == 200
    assert "too long" in response.content.decode()
    assert not User.objects.filter(username="newbie").exists()


def test_username_whose_key_does_not_fit_is_refused_by_bootstrap_admin(db, monkeypatch):
    monkeypatch.setenv("ADMIN_USER", "ß" * 80)
    monkeypatch.setenv("ADMIN_PASSWORD", "long-enough-password")
    with pytest.raises(CommandError, match="too long"):
        call_command("bootstrap_admin")
    assert not User.objects.exists()


def test_email_whose_key_does_not_fit_fails_model_validation(db):
    with pytest.raises(ValidationError, match="too long"):
        User(username="fine", email="ß" * 130 + "@example.org").clean()


def _assert_no_forged_domain(message):
    parts = [message.subject, message.body, *(alt.content for alt in message.alternatives)]
    assert not any("evil.example" in part for part in parts)


def test_email_confirmation_mail_carries_no_forged_domain(client, db, django_user_model, settings):
    settings.ALLOWED_HOSTS = ["evil.example", "testserver"]
    user = django_user_model.objects.create_user("erin", "erin@example.org", "long-test-password-1")
    client.force_login(user)
    client.post(
        reverse("account_email"),
        {"action_add": "", "email": "second@example.org"},
        headers={"host": "evil.example"},
    )
    message = mail.outbox[0]
    assert message.to == ["second@example.org"]
    _assert_no_forged_domain(message)
    assert "http://testserver/accounts/confirm-email/" in message.body


def test_invitation_and_reset_mails_carry_no_forged_domain(inviter, client, settings):
    settings.ALLOWED_HOSTS = ["evil.example", "testserver"]
    settings.EMAIL_CONFIGURED = True
    invite_user(username="newbie", email="newbie@example.org", invited_by=inviter)
    client.post(
        reverse("account_reset_password"),
        {"email": "boss@example.org"},
        headers={"host": "evil.example"},
    )
    assert len(mail.outbox) == 2
    for message in mail.outbox:
        _assert_no_forged_domain(message)


def test_failed_send_shows_the_link_instead(admin_client, email_on, settings, caplog):
    settings.MAILERS = {
        "default": {"BACKEND": "rssphaser.accounts.tests.test_invitations.FailingBackend"}
    }
    response = _post_invite(admin_client)
    assert response.status_code == 200
    assert LINK_PATTERN.search(response.content.decode())
    assert "Could not send the email" in caplog.text


def test_staff_without_add_permission_cannot_open_the_invite_page(
    client, django_user_model, totp_for, pass_second_factor
):
    staff = django_user_model.objects.create_user(
        "clerk", password="long-test-password-1", is_staff=True
    )
    totp_for(staff)
    client.force_login(staff)
    pass_second_factor(client, staff)
    assert client.get(reverse("admin:accounts_user_add")).status_code == 403
    assert client.post(reverse("admin:accounts_user_add"), _invite_form()).status_code == 403
    assert not User.objects.filter(username="newbie").exists()


class FailingBackend:
    """A mailer whose connection always fails."""

    def __init__(self, **options):
        pass

    def send_messages(self, messages):
        raise OSError("connection refused")


def test_a_failure_while_creating_the_account_leaves_no_user_and_sends_nothing(
    inviter, email_on, monkeypatch
):
    def fail(user):
        raise RuntimeError("the address row could not be written")

    monkeypatch.setattr("rssphaser.accounts.invitations.store_verified_email", fail)

    with pytest.raises(RuntimeError):
        invite_user(username="newbie", email="newbie@example.org", invited_by=inviter)

    assert not User.objects.filter(username="newbie").exists()
    assert mail.outbox == []


# --- a lost or expired invitation link can be replaced from the user list ---


def _new_link_action(client, *users, **extra):
    return client.post(
        reverse("admin:accounts_user_changelist"),
        {"action": "new_invitation_link", "_selected_action": [user.pk for user in users]},
        **extra,
    )


def _link_in(response):
    """The link in the page's text field (its value ends at the closing quote)."""
    return LINK_PATTERN.search(response.content.decode()).group().rstrip('"')


def _invited_user(inviter):
    return invite_user(username="newbie", email="newbie@example.org", invited_by=inviter).user


def test_new_invitation_link_is_shown_once_and_works(admin_client, inviter, client, settings):
    settings.EMAIL_CONFIGURED = False
    user = _invited_user(inviter)

    response = _new_link_action(admin_client, user)

    assert response.status_code == 200
    link = _link_in(response)
    assert _set_password(client, link).status_code == 302
    user.refresh_from_db()
    assert user.check_password(GOOD_PASSWORD)


def test_new_invitation_link_is_recorded_without_the_link(admin_client, admin_user, inviter):
    user = _invited_user(inviter)

    response = _new_link_action(admin_client, user)

    link = _link_in(response)
    entry = AuditEntry.objects.get(action="invitation_link_created")
    assert (entry.actor, entry.target) == (admin_user, "newbie")
    assert link not in repr(vars(entry))


def test_new_invitation_link_needs_exactly_one_user_without_a_password(
    admin_client, inviter, django_user_model
):
    invited = _invited_user(inviter)
    active = django_user_model.objects.create_user("settled", password="long-test-password-1")

    for users in ([invited, active], [active], []):
        response = _new_link_action(admin_client, *users, follow=True)
        assert not LINK_PATTERN.search(response.content.decode())

    assert not AuditEntry.objects.filter(action="invitation_link_created").exists()
