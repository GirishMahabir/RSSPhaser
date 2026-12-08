"""Inviting a person: an account with no password yet and a link to choose one."""

from dataclasses import dataclass

from allauth.account.forms import default_token_generator
from allauth.account.utils import user_pk_to_url_str
from django.conf import settings
from django.db import transaction

from rssphaser.accounts.emails import reset_password_key_url, send_invitation_email
from rssphaser.accounts.models import User
from rssphaser.accounts.services import store_verified_email
from rssphaser.core.audit import AuditAction, record


@dataclass(frozen=True)
class Invitation:
    user: User
    link: str
    emailed: bool


def set_password_link(user: User) -> str:
    """The link to allauth's own "set a new password" page, valid for PASSWORD_RESET_TIMEOUT.

    The key has the shape allauth builds for a password reset (user id, a dash, a token), so
    it is single use: the token stops matching once the password changes.
    """
    key = f"{user_pk_to_url_str(user)}-{default_token_generator.make_token(user)}"
    return reset_password_key_url(key)


def invite_user(*, username: str, email: str, invited_by, request=None) -> Invitation:
    with transaction.atomic():
        user = _create_invited_user(username, email)
        link = set_password_link(user)
    # After the account is saved, so the email can never refer to a user that was rolled back.
    emailed = False
    if settings.EMAIL_CONFIGURED:
        emailed = send_invitation_email(user=user, link=link, invited_by=invited_by)
    record(
        AuditAction.USER_INVITED,
        request=request,
        actor=invited_by,
        target=user.get_username(),
        detail={"emailed": emailed},
    )
    return Invitation(user=user, link=link, emailed=emailed)


def _create_invited_user(username: str, email: str) -> User:
    user = User(username=username, email=email)
    user.set_unusable_password()
    user.save()
    store_verified_email(user)
    return user


def renew_invitation(user: User, *, invited_by, request=None) -> Invitation:
    """A fresh link for someone who has not chosen a password yet (the first one was lost or
    expired). It is not emailed: the administrator passes it on, and it is never stored."""
    record(
        AuditAction.INVITATION_LINK_CREATED,
        request=request,
        actor=invited_by,
        target=user.get_username(),
    )
    return Invitation(user=user, link=set_password_link(user), emailed=False)
