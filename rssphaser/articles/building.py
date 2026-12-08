"""Turning a normalized item into article columns that fit: shared by polling and the v1 import."""

from dataclasses import replace

from rssphaser.articles.models import Article
from rssphaser.core.hashing import sha256_hex
from rssphaser.sources.adapters.base import NormalizedItem
from rssphaser.sources.content import canonical_url, content_hash, safe_link

DEDUP_ID_MAX_LENGTH = Article._meta.get_field("dedup_id").max_length
TITLE_MAX_LENGTH = Article._meta.get_field("title").max_length
AUTHOR_MAX_LENGTH = Article._meta.get_field("author").max_length
URL_MAX_LENGTH = Article._meta.get_field("link").max_length


def bounded_item(item: NormalizedItem) -> NormalizedItem | None:
    """The item with title and author cut and an oversized link dropped; None when the dedup id
    is too long, since a cut id could merge two items."""
    if len(item.dedup_id) > DEDUP_ID_MAX_LENGTH:
        return None
    # Adapters return safe links already; checked again because canonical_url fails on a bad port.
    link = fitting(safe_link(item.link), URL_MAX_LENGTH)
    return replace(
        item,
        title=item.title[:TITLE_MAX_LENGTH],
        author=item.author[:AUTHOR_MAX_LENGTH],
        link=link,
    )


def fitting(value: str, max_length: int) -> str:
    """``value``, or empty when it is too long: a cut URL or validator would mean something else."""
    if len(value) > max_length:
        return ""
    return value


def article_fields(item: NormalizedItem) -> dict:
    """The ARTICLE_CONTENT_FIELDS values for an item."""
    canonical = fitting(canonical_url(item.link), URL_MAX_LENGTH)
    return {
        "canonical_url": canonical,
        "canonical_url_hash": sha256_hex(canonical) if canonical else "",
        "identifiers": list(item.identifiers),
        "title": item.title,
        "link": item.link,
        "html": item.html,
        "text": item.text,
        "author": item.author,
        "published_at": item.published,
        "content_hash": content_hash(item.title, item.link, item.text),
        "withdrawn": bool(item.extra.get("withdrawn")),
        "extra": item.extra,
    }
