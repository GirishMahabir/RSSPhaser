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
from rssphaser.feeds.builder import build_rss

LEGACY_FEED_TITLE = "RSSPhaser — Filtered Security Feed"
LINK_FEED_TITLE = "RSSPhaser"


def _inbox_state(workspace) -> tuple[str, datetime | None]:
    """The entity tag and newest match time for the inbox, from one aggregate query."""
    totals = InboxItem.objects.filter(workspace=workspace).aggregate(
        newest=Max("matched_at"), count=Count("id")
    )
    newest = totals["newest"]
    newest_text = newest.isoformat() if newest else ""
    basis = f"{newest_text}:{totals['count']}:{workspace.id}"
    return quote_etag(sha256_hex(basis)), newest


def _feed_response(request, workspace, title):
    """Answer 304 when the reader's copy is current, else the feed, with caching headers."""
    etag, newest = _inbox_state(workspace)
    last_modified = int(newest.timestamp()) if newest else None
    response = get_conditional_response(request, etag=etag, last_modified=last_modified)
    if response is None:
        xml = build_rss(workspace, base_url=settings.PUBLIC_BASE_URL.rstrip("/"), title=title)
        response = HttpResponse(xml, content_type="application/rss+xml; charset=utf-8")
    response["ETag"] = etag
    if last_modified is not None:
        response["Last-Modified"] = http_date(last_modified)
    response["Referrer-Policy"] = "no-referrer"
    # Feeds are per user, so shared caches must not keep them.
    response["Cache-Control"] = "private, max-age=0"
    return response


@require_safe
def feed_rss(request, token):
    """A user's private feed; unknown and revoked tokens look the same."""
    link = services.resolve(token)
    if link is None:
        raise Http404
    return _feed_response(request, link.workspace, LINK_FEED_TITLE)


@require_safe
def legacy_feed(request):
    """The feed of the imported administrator's personal workspace, kept for existing readers."""
    legacy_user = InstanceSettings.get().legacy_feed_user
    if legacy_user is None or not legacy_user.is_active:
        raise Http404
    return _feed_response(request, legacy_user.personal_workspace, LEGACY_FEED_TITLE)
