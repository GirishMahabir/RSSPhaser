"""The "send a test email" check: one message, to the administrator asking, nowhere else."""

from django.conf import settings
from django.utils.translation import gettext as _

from rssphaser.core import mail


class EmailCheckError(Exception):
    """The test email was not sent; the message says why, in words for an administrator."""


def send_test_email(user) -> None:
    if not settings.EMAIL_CONFIGURED:
        raise EmailCheckError(_("Email is not configured: set EMAIL_HOST for the server."))
    if not user.email:
        raise EmailCheckError(_("Your account has no email address to send the test to."))
    sent = mail.send(
        _("RSSPhaser test email"),
        _("This message confirms that RSSPhaser can send email."),
        to=[user.email],
    )
    if not sent:
        raise EmailCheckError(_("The test email could not be sent: the reason is in the web log."))
