"""The one way the application sends email, and the one way it builds a link for an email.

Everything that sends (invitations, alerts, the test email) calls ``send``, so the subject
prefix, the mailer and the handling of a failed send are decided here and nowhere else.
"""

import logging

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

logger = logging.getLogger(__name__)

MAILER = "default"


def absolute_url(path: str) -> str:
    """Turn a site path into a full URL from PUBLIC_BASE_URL.

    Every emailed link is built here, never from the request: a forged Host header must not be
    able to point a link in a genuine email at another site.
    """
    return settings.PUBLIC_BASE_URL.rstrip("/") + path


def subject(text: str) -> str:
    """The subject line: one line, with the same prefix as allauth's own emails."""
    return settings.ACCOUNT_EMAIL_SUBJECT_PREFIX + " ".join(text.split())


def send(
    title: str,
    text: str,
    *,
    to: list[str] = (),
    bcc: list[str] = (),
    html: str | None = None,
) -> bool:
    """Send one message through the default mailer; True when it went out.

    A failed send is logged and reported, not raised: callers decide what a failure means (an
    invitation shows its link instead, an alert is retried). SMTPException is an OSError.
    """
    line = subject(title)
    message = EmailMultiAlternatives(line, text, to=list(to), bcc=list(bcc))
    if html is not None:
        message.attach_alternative(html, "text/html")
    try:
        message.send(using=MAILER)
    except OSError:
        logger.warning("Could not send the email %r", line, exc_info=True)
        return False
    return True
