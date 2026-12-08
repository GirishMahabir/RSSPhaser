from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from rssphaser.core.audit import AuditAction, record
from rssphaser.core.throttle import DIGEST_TEST, throttled
from rssphaser.core.view_helpers import report_refused
from rssphaser.digests import message, services
from rssphaser.digests.forms import DigestForm
from rssphaser.digests.permissions import digest_or_404
from rssphaser.digests.view_helpers import (
    NAV_SECTION,
    framed_by_this_site,
    load_workspace,
    preview_body,
)


@login_required
def digest_list(request, slug):
    workspace = load_workspace(request, slug)
    digests = list(services.digests_with_status(workspace))
    for digest in digests:
        digest.schedule_text = services.schedule_words(digest)
    context = {
        "workspace": workspace,
        "digests": digests,
        "nav_section": NAV_SECTION,
    }
    return render(request, "digests/list.html", context)


def _render_editor(request, workspace, form, digest=None):
    context = {
        "workspace": workspace,
        "form": form,
        "digest": digest,
        "schedule_words": services.schedule_words(digest) if digest else "",
        "nav_section": NAV_SECTION,
    }
    return render(request, "digests/editor.html", context)


def _save(request, workspace, form, digest=None):
    """Save the valid form; the digest, or None with the refusal shown as a message."""
    try:
        return services.save_digest(workspace, digest=digest, **form.cleaned_data)
    except ValidationError as error:  # a limit is reached
        report_refused(request, error)
        return None


def _edit(request, workspace, digest, saved_message):
    """One editor for both pages: `digest` is None for a new digest."""
    form = DigestForm(request.POST or None, workspace=workspace, user=request.user, instance=digest)
    if request.method == "POST" and form.is_valid():
        if _save(request, workspace, form, digest):
            messages.success(request, saved_message)
            return redirect("digest_list", slug=workspace.slug)
    return _render_editor(request, workspace, form, digest)


@login_required
@require_http_methods(["GET", "POST"])
def digest_new(request, slug):
    workspace = load_workspace(request, slug)
    return _edit(request, workspace, None, _("Digest created."))


@login_required
@require_http_methods(["GET", "POST"])
def digest_edit(request, slug, pk):
    workspace = load_workspace(request, slug)
    digest = digest_or_404(workspace, pk)
    return _edit(request, workspace, digest, _("Digest saved."))


@login_required
@require_POST
def digest_toggle(request, slug, pk):
    workspace = load_workspace(request, slug)
    digest = digest_or_404(workspace, pk)
    try:
        services.set_enabled(digest, not digest.enabled)
    except ValidationError as error:  # nothing to send
        report_refused(request, error)
    else:
        message = _("Digest turned on.") if digest.enabled else _("Digest turned off.")
        messages.success(request, message)
    return redirect("digest_list", slug=slug)


@login_required
@require_http_methods(["GET", "POST"])
def digest_delete(request, slug, pk):
    """Confirmation page on GET; deletes on POST."""
    workspace = load_workspace(request, slug)
    digest = digest_or_404(workspace, pk)
    if request.method == "POST":
        services.delete_digest(digest, request=request)
        messages.success(request, _("Digest deleted."))
        return redirect("digest_list", slug=slug)
    context = {"workspace": workspace, "digest": digest, "nav_section": NAV_SECTION}
    return render(request, "digests/confirm_delete.html", context)


@login_required
def digest_preview(request, slug, pk):
    """The page around the preview frame."""
    workspace = load_workspace(request, slug)
    digest = digest_or_404(workspace, pk)
    context = {
        "workspace": workspace,
        "digest": digest,
        "body_url": reverse("digest_preview_body", args=[slug, pk]),
        "nav_section": NAV_SECTION,
    }
    return render(request, "digests/preview.html", context)


@login_required
@framed_by_this_site
def digest_preview_body(request, slug, pk):
    """The email as it would be built from the articles saved so far."""
    workspace = load_workspace(request, slug)
    digest = digest_or_404(workspace, pk)
    now = timezone.now()
    return preview_body(
        digest,
        message.preview_items(digest, now),
        intro=digest.intro,
        subject=digest.subject,
        period=message.preview_period(digest, now),
    )


@login_required
@require_POST
@throttled(DIGEST_TEST)
def digest_test_send(request, slug, pk):
    """Email the preview to the signed-in user only: never to recipients, never via the outbox."""
    workspace = load_workspace(request, slug)
    digest = digest_or_404(workspace, pk)
    if not request.user.email:
        messages.error(request, _("Your account has no email address, so no test was sent."))
    elif _send_test(request, digest):
        record(
            AuditAction.DIGEST_TEST_SENT,
            request=request,
            target=f"digest:{digest.pk}",
            workspace=workspace,
        )
        messages.success(request, _("A test was sent to your email address."))
    else:
        messages.error(request, _("The test could not be sent. Check the email settings."))
    return redirect("digest_edit", slug=slug, pk=pk)


def _send_test(request, digest) -> bool:
    now = timezone.now()
    user = request.user
    msg = message.build(
        digest,
        message.preview_items(digest, now),
        intro=digest.intro,
        subject=digest.subject,
        recipient_name=user.display_name or user.get_username(),
        unsubscribe_url=None,
        period=message.preview_period(digest, now),
    )
    return message.send_message(msg, to=user.email)
