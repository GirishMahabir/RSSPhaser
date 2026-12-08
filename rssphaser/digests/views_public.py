"""The unsubscribe page every digest email links to. No sign-in: the token is the credential."""

import re

from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from rssphaser.core.throttle import UNSUBSCRIBE, throttled
from rssphaser.digests import services, unsubscribe
from rssphaser.digests.models import Digest, DigestRecipient

ONE_CLICK_BODY = re.compile(r"(^|&)List-Unsubscribe=One-Click($|&)")


def _is_one_click(request) -> bool:
    """RFC 8058: a mail provider posts this body for the user, with no page and no CSRF cookie."""
    body = request.body.decode("utf-8", errors="replace")
    return ONE_CLICK_BODY.search(body) is not None


def _shown_name(digest: Digest) -> str:
    """The digest's subject; its name when the subject holds placeholders for one recipient."""
    if "{" in digest.subject:
        return digest.name
    return digest.subject


def _page(request, template: str, recipient: DigestRecipient):
    digest = recipient.digest
    context = {"brand": digest.workspace.display_brand, "digest_name": _shown_name(digest)}
    response = render(request, template, context)
    response["Referrer-Policy"] = "no-referrer"
    return response


# CSRF is off because a mail provider's one-click POST carries no CSRF cookie. The signed token
# in the address is the credential, and the worst a forged request can do is unsubscribe.
@csrf_exempt
@throttled(UNSUBSCRIBE)
@require_http_methods(["GET", "HEAD", "POST"])
def unsubscribe_page(request, token):
    recipient = unsubscribe.recipient_for(token)
    if recipient is None:
        raise Http404
    if request.method != "POST":
        return _page(request, "digests/unsubscribe.html", recipient)
    services.mark_unsubscribed(recipient)
    if _is_one_click(request):
        return HttpResponse()
    return _page(request, "digests/unsubscribed.html", recipient)
