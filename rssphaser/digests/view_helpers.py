"""What the digest views share."""

from django.contrib import messages
from django.http import HttpResponse
from django.utils.csp import CSP
from django.utils.translation import gettext as _
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csp import csp_override

from rssphaser.accounts.models import Workspace
from rssphaser.core.audit import AuditAction, record
from rssphaser.digests import message
from rssphaser.digests.permissions import digest_workspace_or_404

# The navigation entry the digest pages belong to (see includes/nav.html).
NAV_SECTION = "digests"


def load_workspace(request, slug) -> Workspace:
    """The workspace `slug` when digests are on and the viewer owns or administers it; any
    other case is a 404."""
    return digest_workspace_or_404(request.user, slug)


# The body of a preview is an email page that this site shows in a sandboxed frame of its own
# page: it needs inline styles and images, and nothing else. Every other page keeps the site
# policy (which forbids framing).
PREVIEW_BODY_CSP = {
    "default-src": [CSP.NONE],
    "style-src": [CSP.UNSAFE_INLINE],
    "img-src": [CSP.SELF, "data:"],
    "frame-ancestors": [CSP.SELF],
}


def framed_by_this_site(view):
    """Let this one view be framed, and only by pages of this site."""
    return xframe_options_sameorigin(csp_override(PREVIEW_BODY_CSP)(view))


def preview_body(digest, items, *, intro: str, subject: str, period: str) -> HttpResponse:
    """The email's HTML as the preview frame shows it. The preview views of a live digest and of
    a run both answer with this, under `framed_by_this_site`."""
    msg = message.build(
        digest,
        items,
        intro=intro,
        subject=subject,
        recipient_name=_("Jordan Example"),
        unsubscribe_url=None,
        period=period,
    )
    return HttpResponse(msg.html)


def send_test_and_report(request, workspace, digest, items, *, intro, subject, period) -> None:
    """Email the email built from `items` to the signed-in user only (never to recipients, never
    via the outbox) and tell them the result as a message."""
    user = request.user
    if not user.email:
        messages.error(request, _("Your account has no email address, so no test was sent."))
        return
    msg = message.build(
        digest,
        items,
        intro=intro,
        subject=subject,
        recipient_name=user.display_name or user.get_username(),
        unsubscribe_url=None,
        period=period,
    )
    if not message.send_message(msg, to=user.email):
        messages.error(request, _("The test could not be sent. Check the email settings."))
        return
    record(
        AuditAction.DIGEST_TEST_SENT,
        request=request,
        target=f"digest:{digest.pk}",
        workspace=workspace,
    )
    messages.success(request, _("A test was sent to your email address."))
