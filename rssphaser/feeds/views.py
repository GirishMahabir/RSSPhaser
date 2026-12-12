from datetime import datetime

from django.conf import settings
from django.db.models import Count, Max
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


def _inbox_state(workspace) -> tuple[str, datetime | None]:
    """The entity tag and newest match time for the inbox, from one aggregate query."""
    totals = InboxItem.objects.filter(workspace=workspace).aggregate(
        newest=Max("matched_at"), count=Count("id")
    )
    newest = totals["newest"]
    newest_text = newest.isoformat() if newest else ""
    return _etag(newest_text, totals["count"], workspace.id), newest


def _collection_state(collection) -> tuple[str, datetime | None]:
    """The entity tag and newest add time for a collection. A client-note edit changes neither,
    so it reaches readers only with the next add or remove: accepted, to keep this one query."""
    live = collection.saved_articles.filter(removed_at__isnull=True)
    totals = live.aggregate(newest=Max("added_at"), count=Count("id"))
    newest = totals["newest"]
    newest_text = newest.isoformat() if newest else ""
    return _etag("collection", newest_text, totals["count"], collection.id), newest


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
