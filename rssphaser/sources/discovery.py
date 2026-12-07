"""Looking at a web address a member typed, to tell a feed from a page that links to feeds."""

from dataclasses import dataclass

from rssphaser.sources.content import discover_feeds
from rssphaser.sources.http import SafeHttpClient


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
