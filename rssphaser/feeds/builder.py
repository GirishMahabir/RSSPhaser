"""Build the RSS 2.0 output for a workspace's inbox or one collection."""

from django.utils.feedgenerator import Rss201rev2Feed

from rssphaser.articles.models import InboxItem
from rssphaser.articles.services import newest_first
from rssphaser.library.models import SavedArticle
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
    """The workspace's newest items, in the inbox's order."""
    items = InboxItem.objects.filter(workspace=workspace).select_related("article", "subscription")
    return list(newest_first(items)[:FEED_ITEM_CAP])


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


def _new_feed(base_url: str, title: str) -> InboxRssFeed:
    return InboxRssFeed(title=title, link=base_url, description=FEED_DESCRIPTION, language="en")


def build_rss(workspace, *, base_url: str, title: str) -> bytes:
    """The RSS document for ``workspace``'s newest inbox items."""
    feed = _new_feed(base_url, title)
    for item in newest_inbox_items(workspace):
        _add_item(feed, item)
    return feed.writeString("utf-8").encode("utf-8")


def live_saved_articles(collection) -> list[SavedArticle]:
    """The collection's items that are not removed, newest first."""
    saved = collection.saved_articles.filter(removed_at__isnull=True).select_related("article")
    return list(saved.order_by("-added_at", "-pk")[:FEED_ITEM_CAP])


def _add_saved_item(feed: InboxRssFeed, saved: SavedArticle) -> None:
    """Only title, link, source label, date and the client note: never comments or upstream
    HTML, since a partner is a third party."""
    feed.add_item(
        title=saved.article.title or "(untitled)",
        link=saved.link,
        description=saved.client_note or None,
        pubdate=saved.added_at,
        # Stable across remove and undo, so readers do not show the item twice.
        unique_id=f"rssphaser-saved-{saved.pk}",
        unique_id_is_permalink=False,
        categories=[saved.source_label] if saved.source_label else [],
    )


def build_collection_rss(collection, *, base_url: str, title: str) -> bytes:
    """The RSS document for ``collection``'s live items."""
    feed = _new_feed(base_url, title)
    for saved in live_saved_articles(collection):
        _add_saved_item(feed, saved)
    return feed.writeString("utf-8").encode("utf-8")
