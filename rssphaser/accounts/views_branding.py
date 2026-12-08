"""The branding page of a workspace, and the public logo its emails load."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods

from rssphaser.accounts.branding import HASH_LENGTH
from rssphaser.accounts.forms_branding import BrandingForm
from rssphaser.accounts.models import Workspace
from rssphaser.accounts.views import NAV_SECTION
from rssphaser.core.view_helpers import report_invalid
from rssphaser.digests.permissions import digest_workspace_or_404

LOGO_CACHE_CONTROL = "public, max-age=31536000, immutable"


@login_required
@require_http_methods(["GET", "POST"])
def workspace_branding(request, slug):
    workspace = digest_workspace_or_404(request.user, slug)
    form = BrandingForm(request.POST or None, request.FILES or None, instance=workspace)
    if request.method == "POST":
        if form.is_valid():
            form.save()
            messages.success(request, _("Branding saved."))
            return redirect("workspace_branding", slug=workspace.slug)
        report_invalid(request, form)
    context = {"workspace": workspace, "form": form, "nav_section": NAV_SECTION}
    return render(request, "accounts/branding.html", context)


@require_GET
def workspace_logo(request, slug, hash16):
    """The logo for email clients, which carry no session. The hash in the address changes
    with the logo, so a stale address is a 404 and a current one may be cached for good."""
    workspace = Workspace.objects.filter(slug=slug, logo__isnull=False).first()
    if workspace is None or workspace.logo_hash[:HASH_LENGTH] != hash16:
        raise Http404
    response = HttpResponse(bytes(workspace.logo), content_type=workspace.logo_type)
    response["Cache-Control"] = LOGO_CACHE_CONTROL
    response["X-Content-Type-Options"] = "nosniff"
    return response
