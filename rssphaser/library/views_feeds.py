"""Feed links of a collection. Only an owner of the collection reaches these views; everyone
else gets a 404, checked on every request. A link is looked up through the collection, so one
of another collection (or an inbox link) is a 404 too."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from rssphaser.core.view_helpers import report_invalid, report_refused
from rssphaser.feeds import services
from rssphaser.feeds.forms import CollectionFeedLinkForm
from rssphaser.library.view_helpers import back_to, load_collection


def _back_to_feeds(slug, pk):
    return back_to(slug, pk, "feeds")


@login_required
@require_POST
def collection_feed_new(request, slug, pk):
    _workspace, access = load_collection(request, slug, pk, "owner")
    form = CollectionFeedLinkForm(request.POST)
    if not form.is_valid():
        report_invalid(request, form)
        return _back_to_feeds(slug, pk)
    label = form.cleaned_data["label"].strip()
    try:
        _link, token = services.create_collection_feed_link(
            request.user, access.collection, label, request=request
        )
    except ValidationError as error:  # the user has all the links they may have
        report_refused(request, error)
        return _back_to_feeds(slug, pk)
    # Sessions live in the database, so the address never travels in a cookie.
    request.session[services.NEW_URL_SESSION_KEY] = services.feed_url(token)
    return _back_to_feeds(slug, pk)


@login_required
@require_POST
def collection_feed_revoke(request, slug, pk, link_pk):
    _workspace, access = load_collection(request, slug, pk, "owner")
    link = get_object_or_404(access.collection.feed_links, pk=link_pk)
    services.revoke(link, request=request)
    messages.success(request, _("Feed link revoked."))
    return _back_to_feeds(slug, pk)
