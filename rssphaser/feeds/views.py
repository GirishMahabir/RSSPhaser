from datetime import datetime

from django.conf import settings
from django.db.models import Count, Max, Q
from django.http import Http404, HttpResponse
from django.utils.cache import get_conditional_response
from django.utils.http import http_date, quote_etag
from django.views.decorators.http import require_safe

from rssphaser.articles.models import InboxItem
from rssphaser.core.hashing import sha256_hex
from rssphaser.core.models import InstanceSettings
from rssphaser.feeds import services
from rssphaser.feeds.builder import build_collection_rss, build_rss
from rssphaser.feeds.models import FeedLink

LEGACY_FEED_TITLE = "RSSPhaser — Filtered Security Feed"
LINK_FEED_TITLE = "RSSPhaser"


def _etag(*parts) -> str:
    return quote_etag(sha256_hex(":".join(str(part) for part in parts)))


def _feed_state(identity: tuple, count: int, times: list) -> tuple[str, datetime | None]:
    """The entity tag and newest time of a feed. ``identity`` says which feed, ``times`` are the
    moments its content can change at (None for "never"); the tag changes with any of them."""
    changed_at = [moment for moment in times if moment is not None]
    times_text = ",".join(moment.isoformat() if moment else "" for moment in times)
    return _etag(*identity, count, times_text), max(changed_at, default=None)


def _inbox_state(workspace) -> tuple[str, datetime | None]:
    """The entity tag and newest match time for the inbox, from one aggregate query."""
    totals = InboxItem.objects.filter(workspace=workspace).aggregate(
        newest=Max("matched_at"), count=Count("id")
    )
    return _feed_state((workspace.id,), totals["count"], [totals["newest"]])


def _collection_state(collection) -> tuple[str, datetime | None]:
    """The entity tag and newest change time for a collection, from one aggregate query.

    The tag also moves on a rename and on any removal or undo (``removed_at`` over all rows,
    live or not). A client-note edit changes none of these, so it reaches readers only with the
    next change: accepted, to keep this one query."""
    live = Q(removed_at__isnull=True)
    totals = collection.saved_articles.aggregate(
        newest_add=Max("added_at", filter=live),
        newest_removal=Max("removed_at"),
        count=Count("id", filter=live),
    )
    times = [totals["newest_add"], totals["newest_removal"]]
    return _feed_state(("collection", collection.id, collection.name), totals["count"], times)


def _feed_response(request, state, render):
    """Answer 304 when the reader's copy is current, else the feed, with caching headers.

    ``state`` is (etag, newest time); ``render`` builds the XML and only runs when needed.
    """
    etag, newest = state
    last_modified = int(newest.timestamp()) if newest else None
    response = get_conditional_response(request, etag=etag, last_modified=last_modified)
    if response is None:
        response = HttpResponse(render(), content_type="application/rss+xml; charset=utf-8")
    response["ETag"] = etag
    if last_modified is not None:
        response["Last-Modified"] = http_date(last_modified)
    response["Referrer-Policy"] = "no-referrer"
    # Feeds are per user, so shared caches must not keep them.
    response["Cache-Control"] = "private, max-age=0"
    return response


def _inbox_response(request, workspace, title):
    def render():
        return build_rss(workspace, base_url=_base_url(), title=title)

    return _feed_response(request, _inbox_state(workspace), render)


def _collection_response(request, collection):
    title = f"{LINK_FEED_TITLE}: {collection.name}"

    def render():
        return build_collection_rss(collection, base_url=_base_url(), title=title)

    return _feed_response(request, _collection_state(collection), render)


def _base_url() -> str:
    return settings.PUBLIC_BASE_URL.rstrip("/")


@require_safe
def feed_rss(request, token):
    """A user's private feed; unknown and revoked tokens look the same."""
    link = services.resolve(token)
    if link is None:
        raise Http404
    if link.scope == FeedLink.Scope.COLLECTION:
        return _collection_response(request, link.collection)
    return _inbox_response(request, link.workspace, LINK_FEED_TITLE)


@require_safe
def legacy_feed(request):
    """The feed of the imported administrator's personal workspace, kept for existing readers."""
    legacy_user = InstanceSettings.get().legacy_feed_user
    if legacy_user is None or not legacy_user.is_active:
        raise Http404
    return _inbox_response(request, legacy_user.personal_workspace, LEGACY_FEED_TITLE)
