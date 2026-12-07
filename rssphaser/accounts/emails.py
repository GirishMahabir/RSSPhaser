"""Emails the application sends on its own: the invitation, and the links in them."""

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse

TEMPLATE_PREFIX = "account/email/invitation"


def absolute_url(path: str) -> str:
    """Turn a site path into a full URL from PUBLIC_BASE_URL.

    Every emailed link is built here, never from the request: a forged Host header must not be
    able to point a link in a genuine email at another site.
    """
    return settings.PUBLIC_BASE_URL.rstrip("/") + path


def reset_password_key_url(key: str) -> str:
    """The link to allauth's "set a new password" page for a key of the form ``<uid>-<token>``."""
    # allauth's URL takes the key as two parts joined by a dash, which reverse() cannot split.
    path = reverse("account_reset_password_from_key", kwargs={"uidb36": "UID", "key": "KEY"})
    return absolute_url(path.replace("UID-KEY", key))


def send_invitation_email(*, user, link: str, invited_by) -> None:
    context = {
        "user": user,
        "link": link,
        "inviter": invited_by.display_name or invited_by.get_username(),
        "valid_days": settings.PASSWORD_RESET_TIMEOUT // 86400,
    }
    # The subject is one line; the template may wrap it.
    subject = " ".join(render_to_string(f"{TEMPLATE_PREFIX}_subject.txt", context).split())
    message = EmailMultiAlternatives(
        subject,
        render_to_string(f"{TEMPLATE_PREFIX}_message.txt", context),
        to=[user.email],
    )
    message.attach_alternative(
        render_to_string(f"{TEMPLATE_PREFIX}_message.html", context), "text/html"
    )
    message.send(using="default")
