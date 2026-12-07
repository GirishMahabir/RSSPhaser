"""Build the RSS 2.0 output for a workspace's inbox."""

from django.db.models import F
from django.utils.feedgenerator import Rss201rev2Feed

from rssphaser.articles.models import InboxItem
from rssphaser.sources.content import safe_link

FEED_ITEM_CAP = 200
FEED_DESCRIPTION = "Keyword-filtered aggregation of security RSS/Atom feeds."


class _OmitEmptyLink:
    """Wraps an XML handler so an empty ``<link>`` is not written."""

    def __init__(self, handler):
        self._handler = handler

    def addQuickElement(self, name, contents=None, attrs=None):  # noqa: N802 - handler API
        if name == "link" and not contents:
            return
        self._handler.addQuickElement(name, contents, attrs)


class InboxRssFeed(Rss201rev2Feed):
    """Django's RSS 2.0 feed, except that an item without a link has no ``<link>`` element."""

    def add_item_elements(self, handler, item):
        super().add_item_elements(_OmitEmptyLink(handler), item)


def newest_inbox_items(workspace) -> list[InboxItem]:
    """The workspace's newest items by article date (undated last), then by match time."""
    items = (
        InboxItem.objects.filter(workspace=workspace)
        .select_related("article", "subscription")
        .order_by(F("article__published_at").desc(nulls_last=True), "-matched_at")
    )
    return list(items[:FEED_ITEM_CAP])


def _add_item(feed: InboxRssFeed, item: InboxItem) -> None:
    article = item.article
    categories = [item.subscription.label] if item.subscription else []
    feed.add_item(
        title=article.title or "(untitled)",
        link=safe_link(article.link),
        description=article.html or None,
        author_name=article.author or None,
        pubdate=article.published_at or item.matched_at,
        unique_id=article.dedup_id,
        unique_id_is_permalink=False,
        categories=categories,
    )


def build_rss(workspace, *, base_url: str, title: str) -> bytes:
    """The RSS document for ``workspace``'s newest inbox items."""
    feed = InboxRssFeed(title=title, link=base_url, description=FEED_DESCRIPTION, language="en")
    for item in newest_inbox_items(workspace):
        _add_item(feed, item)
    return feed.writeString("utf-8").encode("utf-8")
