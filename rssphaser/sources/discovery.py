"""Feed discovery: telling a feed address from a web page, and reading the feeds a page
announces."""

from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin

from rssphaser.sources.content import safe_link
from rssphaser.sources.http import SafeHttpClient

FEED_TYPES = {"application/rss+xml", "application/atom+xml"}
MAX_DISCOVERED_FEEDS = 10


@dataclass(frozen=True)
class AddressCheck:
    is_page: bool  # the answer is an HTML page, not a feed
    feeds: list[str]  # the feeds the page announces; empty unless it is a page


def check_address(address: str, http: SafeHttpClient) -> AddressCheck:
    """Fetch the address once. Raises FetchError when it cannot be fetched."""
    result = http.get(address)
    is_page = "html" in result.headers.get("content-type", "").lower()
    if not is_page:
        return AddressCheck(is_page=False, feeds=[])
    html = result.body.decode("utf-8", errors="replace")
    return AddressCheck(is_page=True, feeds=discover_feeds(html, result.final_url))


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


def discover_feeds(html: str, base_url: str) -> list[str]:
    """Return the feed addresses a web page announces, resolved against ``base_url``."""
    finder = _FeedLinkFinder(base_url)
    finder.feed(html)
    return finder.feeds[:MAX_DISCOVERED_FEEDS]
