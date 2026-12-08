"""A stand-in for the safe HTTP client that answers from memory, so polling needs no network.

It has the client's ``get`` signature and returns its ``HttpResult``, so the RSS adapter and the
pipeline cannot tell it from the real client.
"""

import re
import threading
from email.utils import format_datetime

from django.utils import timezone

from rssphaser.core.hashing import sha256_hex
from rssphaser.loadtest.seeding import WORDLIST
from rssphaser.sources.http import HttpResult

ITEMS_PER_FEED = 10
MATCHING_ITEMS_PER_FEED = 5  # the rest of a feed's items hold no wordlist term
FEED_NUMBER = re.compile(r"//feed-(\d+)\.")

FEED_TEMPLATE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<rss version="2.0"><channel><title>Feed {number}</title>'
    "<link>https://feed-{number}.example.org/</link><description>Load test</description>"
    "{items}</channel></rss>"
)
ITEM_TEMPLATE = (
    '<item><title>{title}</title><link>{link}</link><guid isPermaLink="false">{guid}</guid>'
    "<pubDate>{published}</pubDate><description>{title}</description></item>"
)


class CannedFeedClient:
    """Serves a fixed feed per URL with an ETag, and answers 304 to a matching ``etag``.

    ``run_id`` is part of every item's identifier and so of the ETag: each benchmark run brings
    items the database has not seen, whatever earlier runs left behind.
    """

    def __init__(self, run_id: str):
        self._run_id = run_id
        self._published = format_datetime(timezone.now())
        self._not_modified_count = 0
        self._lock = threading.Lock()

    @property
    def not_modified_count(self) -> int:
        return self._not_modified_count

    def get(self, url, *, etag=None, last_modified=None, headers=None) -> HttpResult:
        body = self._body(url)
        current_etag = f'"{sha256_hex(body)}"'
        if etag == current_etag:
            self._count_not_modified()
            return HttpResult(304, {"etag": current_etag}, b"", url)
        return HttpResult(200, {"etag": current_etag}, body.encode(), url)

    def _count_not_modified(self) -> None:
        with self._lock:
            self._not_modified_count += 1

    def _body(self, url: str) -> str:
        number = int(FEED_NUMBER.search(url).group(1))
        items = "".join(self._item(number, position) for position in range(ITEMS_PER_FEED))
        return FEED_TEMPLATE.format(number=number, items=items)

    def _item(self, number: int, position: int) -> str:
        if position < MATCHING_ITEMS_PER_FEED:
            title = f"{WORDLIST[(number + position) % len(WORDLIST)]} advisory {number}-{position}"
        else:
            title = f"Newsletter {number}-{position}"
        return ITEM_TEMPLATE.format(
            title=title,
            link=f"https://feed-{number}.example.org/{self._run_id}/{position}",
            guid=f"{self._run_id}-{number}-{position}",
            published=self._published,
        )
