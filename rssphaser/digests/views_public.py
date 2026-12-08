"""The unsubscribe page every digest email links to. No sign-in: the token is the credential."""

from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from rssphaser.core.throttle import UNSUBSCRIBE, allow_request, too_many_requests
from rssphaser.digests import services, unsubscribe
from rssphaser.digests.message import PLACEHOLDER
from rssphaser.digests.models import Digest, DigestRecipient


def _is_one_click(request) -> bool:
    """RFC 8058: a mail provider posts this field for the user, as form or multipart data."""
    return request.POST.get("List-Unsubscribe") == "One-Click"


def _shown_name(digest: Digest) -> str:
    """The digest's subject; its name when the subject holds placeholders for one recipient."""
    if PLACEHOLDER.search(digest.subject):
        return digest.name
    return digest.subject


def _page(request, template: str, recipient: DigestRecipient):
    digest = recipient.digest
    context = {
        "brand": digest.workspace.display_brand,
        "digest_name": _shown_name(digest),
        "already_unsubscribed": recipient.unsubscribed_at is not None,
    }
    response = render(request, template, context)
    response["Referrer-Policy"] = "no-referrer"
    return response


def _refuse_unknown_token(request):
    """404 like any unknown path. Only failed lookups are counted: mailbox providers and link
    scanners share addresses, and their valid unsubscribes must never be dropped."""
    if not allow_request(request, UNSUBSCRIBE):
        return too_many_requests(request, UNSUBSCRIBE)
    raise Http404


# CSRF is off because a mail provider's one-click POST carries no CSRF cookie. The signed token
# in the address is the credential, and the worst a forged request can do is unsubscribe.
@csrf_exempt
@require_http_methods(["GET", "HEAD", "POST"])
def unsubscribe_page(request, token):
    recipient = unsubscribe.recipient_for(token)
    if recipient is None:
        return _refuse_unknown_token(request)
    if request.method != "POST":
        return _page(request, "digests/unsubscribe.html", recipient)
    services.mark_unsubscribed(recipient)
    if _is_one_click(request):
        return HttpResponse()
    return _page(request, "digests/unsubscribed.html", recipient)
