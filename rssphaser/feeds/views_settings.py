from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Exists, OuterRef
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from rssphaser.accounts.models import WorkspaceMember
from rssphaser.feeds import services
from rssphaser.feeds.forms import FeedLinkForm
from rssphaser.feeds.models import FeedLink


def _feed_url(token: str) -> str:
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    return base + reverse("feed_rss", kwargs={"token": token})


NEW_URL_SESSION_KEY = "new_feed_link_url"
# The navigation entry these pages belong to (see includes/nav.html).
NAV_SECTION = "feed_links"


def _render_page(request, form):
    """The page with the user's links; a link created just before is shown once, then forgotten."""
    members = WorkspaceMember.objects.filter(user=request.user, workspace=OuterRef("workspace"))
    links = (
        FeedLink.objects.filter(user=request.user)
        .select_related("workspace")
        .annotate(is_member=Exists(members))
        .order_by("-created_at", "-pk")
    )
    new_url = request.session.pop(NEW_URL_SESSION_KEY, "")
    context = {"links": links, "form": form, "new_url": new_url, "nav_section": NAV_SECTION}
    return render(request, "feeds/settings.html", context)


@login_required
@never_cache
@require_http_methods(["GET", "POST"])
def feed_settings(request):
    """List the user's feed links; a POST creates one and redirects to show its address once."""
    if request.method != "POST":
        return _render_page(request, FeedLinkForm(user=request.user))
    form = FeedLinkForm(request.POST, user=request.user)
    if not form.is_valid():
        return _render_page(request, form)
    try:
        _link, token = services.create_feed_link(
            request.user,
            form.cleaned_data["workspace"],
            form.cleaned_data["label"].strip(),
            request=request,
        )
    except ValidationError as error:  # the user has all the links they may have
        form.add_error(None, error)
        return _render_page(request, form)
    # Sessions live in the database, so the address never travels in a cookie.
    request.session[NEW_URL_SESSION_KEY] = _feed_url(token)
    return redirect("feed_settings")


@login_required
@require_POST
def feed_link_revoke(request, pk):
    link = get_object_or_404(FeedLink, pk=pk, user=request.user)
    services.revoke(link, request=request)
    messages.success(request, _("Feed link revoked."))
    return redirect("feed_settings")
