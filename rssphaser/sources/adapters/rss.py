"""The RSS and Atom source type."""

import hashlib
import io
from calendar import timegm
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit

import feedparser
from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from rssphaser.sources.adapters.base import FetchResult, NormalizedItem, SourceAdapter
from rssphaser.sources.content import (
    extract_identifiers,
    html_to_text,
    normalized_url_parts,
    safe_link,
    sanitize_html,
)
from rssphaser.sources.errors import FetchError
from rssphaser.sources.http import HttpResult, SafeHttpClient

MAX_TEXT_LENGTH = 100_000
ERROR_STATUS_START = 400
NOT_MODIFIED = 304


class RssConfigForm(forms.Form):
    """The form for adding a feed."""

    url = forms.URLField(label=_("Feed address"), max_length=2048, assume_scheme="https")


class RssAdapter(SourceAdapter):
    """Reads RSS and Atom feeds through the safe HTTP client."""

    kind = "rss"
    label = "RSS or Atom feed"
    minimum_interval_minutes = 5
    sample_config = {"url": "https://github.blog/security/feed/"}

    def config_form_class(self) -> type[forms.Form]:
        return RssConfigForm

    def canonical_config(self, raw: dict) -> dict:
        try:
            parts = normalized_url_parts(raw.get("url", ""))
        except ValueError:
            raise ValidationError(_("Enter a valid feed address.")) from None
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValidationError(_("Enter an http or https address."))
        if "@" in parts.netloc:
            raise ValidationError(_("Addresses with a user name or password are not supported."))
        return {"url": urlunsplit(parts)}

    def display_url(self, config: dict) -> str:
        parts = urlsplit(config["url"])
        return urlunsplit(parts._replace(query=""))

    def fetch(self, source, http: SafeHttpClient) -> FetchResult:
        try:
            result = http.get(
                source.config["url"],
                etag=source.etag or None,
                last_modified=source.last_modified or None,
            )
        except FetchError as error:
            return FetchResult("error", error=str(error))
        if result.status == NOT_MODIFIED:
            return FetchResult("not_modified")
        if result.status >= ERROR_STATUS_START:
            return FetchResult(
                "error",
                error=f"HTTP {result.status}",
                retry_after_seconds=retry_after_seconds(result),
            )
        return _parse_feed(result)


def retry_after_seconds(result: HttpResult) -> int | None:
    """The Retry-After delay in seconds; an HTTP date or anything else is ignored."""
    value = result.headers.get("retry-after", "").strip()
    if value.isascii() and value.isdigit():
        return int(value)
    return None


def _parse_feed(result: HttpResult) -> FetchResult:
    """Parse the body as a stream: feedparser reads bytes or strings as a file path or address."""
    parsed = feedparser.parse(io.BytesIO(result.body), response_headers=result.headers)
    is_feed = bool(parsed.version)
    if not parsed.entries and (parsed.bozo or not is_feed):
        reason = type(parsed.get("bozo_exception")).__name__ if parsed.bozo else "NotAFeed"
        return FetchResult("error", error=f"malformed feed: {reason}")
    state = {
        "etag": result.headers.get("etag", ""),
        "last_modified": result.headers.get("last-modified", ""),
    }
    normalized = [normalize_entry(entry) for entry in parsed.entries]
    items = [item for item in normalized if _has_content(item)]
    return FetchResult("ok", items=items, state=state)


def _has_content(item: NormalizedItem) -> bool:
    """False for an entry that carries nothing, such as one cut short by a truncated feed."""
    return bool(item.title or item.link or item.text)


def normalize_entry(entry) -> NormalizedItem:
    """Turn a feedparser entry into the item every adapter produces."""
    title = entry.get("title", "")
    body = _entry_body(entry)
    text = html_to_text(body)[:MAX_TEXT_LENGTH]
    return NormalizedItem(
        dedup_id=_dedup_id(entry),
        title=title,
        link=safe_link(entry.get("link", "")),
        html=sanitize_html(body),
        text=text,
        author=entry.get("author") or "",
        published=_published_time(entry),
        identifiers=extract_identifiers(f"{title}\n{text}"),
    )


def _dedup_id(entry) -> str:
    """Same rule as v1, on the raw values, so the legacy feed does not repost old items."""
    raw_id = entry.get("id") or entry.get("guid")
    if raw_id:
        basis = raw_id
    else:
        basis = entry.get("link", "") + "\n" + entry.get("title", "")
    return hashlib.sha256(basis.encode("utf-8", "replace")).hexdigest()


def _entry_body(entry) -> str:
    """The fullest text the entry offers: content, else summary, else description."""
    content = entry.get("content")
    if content:
        return content[0].get("value", "") or ""
    return entry.get("summary", "") or entry.get("description", "") or ""


def _published_time(entry) -> datetime | None:
    """The publication (else update) time as an aware UTC datetime, if the feed gives one."""
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    try:
        return datetime.fromtimestamp(timegm(parsed), tz=UTC)
    except (ValueError, OverflowError, TypeError):
        return None
