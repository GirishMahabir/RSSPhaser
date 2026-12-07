"""Feed discovery: telling a feed address from a web page, and reading the feeds a page
announces."""

from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from rssphaser.sources.adapters.base import SourceAdapter
from rssphaser.sources.content import safe_link
from rssphaser.sources.errors import FetchError
from rssphaser.sources.http import SafeHttpClient

FEED_TYPES = {"application/rss+xml", "application/atom+xml"}
MAX_DISCOVERED_FEEDS = 10


@dataclass(frozen=True)
class Discovery:
    """What an address typed on the new-source page turned out to be."""

    is_feed: bool = False  # the address is a feed itself: subscribe to it as typed
    feeds: list[str] = field(default_factory=list)  # else the feeds its page announces
    error: str = ""  # why there is nothing to offer


def discover(adapter: SourceAdapter, raw_config: dict, http: SafeHttpClient) -> Discovery:
    """Fetch the address of ``raw_config`` once and tell a feed from a page announcing feeds."""
    try:
        address = adapter.canonical_config(raw_config)["url"]
    except ValidationError as error:
        return Discovery(error=" ".join(error.messages))
    try:
        result = http.get(address)
    except FetchError as error:
        return Discovery(error=str(error))
    is_page = "html" in result.headers.get("content-type", "").lower()
    if not is_page:
        return Discovery(is_feed=True)
    html = result.body.decode("utf-8", errors="replace")
    feeds = announced_feeds(html, result.final_url)
    if not feeds:
        return Discovery(error=gettext("No feeds were found on that page."))
    return Discovery(feeds=feeds)


class _FeedLinkFinder(HTMLParser):
    """Collects the addresses of ``<link rel="alternate">`` elements that announce a feed."""

    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self.feeds: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag != "link":
            return
        attributes = dict(attrs)
        relations = (attributes.get("rel") or "").lower().split()
        feed_type = (attributes.get("type") or "").lower()
        if "alternate" not in relations or feed_type not in FEED_TYPES:
            return
        address = safe_link(urljoin(self.base_url, attributes.get("href") or ""))
        if address and address not in self.feeds:
            self.feeds.append(address)


def announced_feeds(html: str, base_url: str) -> list[str]:
    """Return the feed addresses a web page announces, resolved against ``base_url``."""
    finder = _FeedLinkFinder(base_url)
    finder.feed(html)
    return finder.feeds[:MAX_DISCOVERED_FEEDS]
