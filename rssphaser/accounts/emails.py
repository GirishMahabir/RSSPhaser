"""The invitation email, and the link in it."""

from django.conf import settings
from django.template.loader import render_to_string
from django.urls import reverse

from rssphaser.core import mail

TEMPLATE_PREFIX = "account/email/invitation"


def reset_password_key_url(key: str) -> str:
    """The link to allauth's "set a new password" page for a key of the form ``<uid>-<token>``."""
    # allauth's URL takes the key as two parts joined by a dash, which reverse() cannot split.
    path = reverse("account_reset_password_from_key", kwargs={"uidb36": "UID", "key": "KEY"})
    return mail.absolute_url(path.replace("UID-KEY", key))


def send_invitation_email(*, user, link: str, invited_by) -> bool:
    """Send the invitation; False when it could not be sent (see core.mail.send)."""
    context = {
        "user": user,
        "link": link,
        "inviter": invited_by.display_name or invited_by.get_username(),
        "valid_days": settings.PASSWORD_RESET_TIMEOUT // 86400,
    }
    return mail.send(
        render_to_string(f"{TEMPLATE_PREFIX}_subject.txt", context),
        render_to_string(f"{TEMPLATE_PREFIX}_message.txt", context),
        to=[user.email],
        html=render_to_string(f"{TEMPLATE_PREFIX}_message.html", context),
    )
