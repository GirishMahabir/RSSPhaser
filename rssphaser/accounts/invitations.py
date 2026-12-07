"""Inviting a person: an account with no password yet and a link to choose one."""

import logging
from dataclasses import dataclass

from allauth.account.forms import default_token_generator
from allauth.account.utils import user_pk_to_url_str
from django.conf import settings

from rssphaser.accounts.emails import reset_password_key_url, send_invitation_email
from rssphaser.accounts.models import User
from rssphaser.accounts.services import store_verified_email
from rssphaser.core.audit import AuditAction, record

logger = logging.getLogger(__name__)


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


def _try_to_email(user: User, link: str, invited_by) -> bool:
    """Send the invitation; a mail failure must not lose the invitation, so report it instead."""
    try:
        send_invitation_email(user=user, link=link, invited_by=invited_by)
    except OSError:  # includes smtplib.SMTPException
        logger.warning("Could not send the invitation email to user %s", user.pk, exc_info=True)
        return False
    return True


def invite_user(*, username: str, email: str, invited_by, request=None) -> Invitation:
    user = User(username=username, email=email)
    user.set_unusable_password()
    user.save()
    store_verified_email(user)
    link = set_password_link(user)
    emailed = settings.EMAIL_CONFIGURED and _try_to_email(user, link, invited_by)
    record(
        AuditAction.USER_INVITED,
        request=request,
        actor=invited_by,
        target=user.get_username(),
        detail={"emailed": emailed},
    )
    return Invitation(user=user, link=link, emailed=emailed)
