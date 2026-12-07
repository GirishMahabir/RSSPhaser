from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from rssphaser.feeds import services
from rssphaser.feeds.forms import FeedLinkForm, user_workspaces
from rssphaser.feeds.models import FeedLink


def _feed_url(token: str) -> str:
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    return base + reverse("feed_rss", kwargs={"token": token})


def _render_page(request, form, new_url=""):
    links = (
        FeedLink.objects.filter(user=request.user, workspace__in=user_workspaces(request.user))
        .select_related("workspace")
        .order_by("-created_at", "-pk")
    )
    context = {"links": links, "form": form, "new_url": new_url}
    return render(request, "feeds/settings.html", context)


@login_required
def feed_settings(request):
    """List the user's feed links; on POST create one and show its address this once."""
    if request.method != "POST":
        return _render_page(request, FeedLinkForm(user=request.user))
    form = FeedLinkForm(request.POST, user=request.user)
    if not form.is_valid():
        return _render_page(request, form)
    _link, token = services.create_feed_link(
        request.user, form.cleaned_data["workspace"], form.cleaned_data["label"].strip()
    )
    return _render_page(request, FeedLinkForm(user=request.user), new_url=_feed_url(token))


@login_required
@require_POST
def feed_link_revoke(request, pk):
    link = get_object_or_404(FeedLink, pk=pk, user=request.user)
    services.revoke(link)
    messages.success(request, _("Feed link revoked."))
    return redirect("feed_settings")
