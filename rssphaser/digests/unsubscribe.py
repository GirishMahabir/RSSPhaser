"""The signed link at the foot of every digest email.

The token names one recipient row and never expires: an old email must still unsubscribe.
"""

from django.core import signing

from rssphaser.core.mail import absolute_url
from rssphaser.digests.models import DigestRecipient

SALT = "digests.unsubscribe"

# The public page is routed at this path (Task 10 gives it the name digest_unsubscribe).
PATH = "/u/{token}/"


def token_for(recipient: DigestRecipient) -> str:
    return signing.dumps(recipient.pk, salt=SALT)


def recipient_for(token: str) -> DigestRecipient | None:
    """The recipient a token names; None for a forged, damaged or stale token."""
    try:
        pk = signing.loads(token, salt=SALT)
    except signing.BadSignature:
        return None
    return DigestRecipient.objects.filter(pk=pk).first()


def url_for(recipient: DigestRecipient) -> str:
    return absolute_url(PATH.format(token=token_for(recipient)))
