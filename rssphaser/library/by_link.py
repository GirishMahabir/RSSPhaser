"""Adding an article to a collection by its web address.

The page is fetched once through the safe HTTP client and kept as an article of one instance-wide
source that no subscription points at, so the scheduler never polls it.
"""

from html import escape
from html.parser import HTMLParser
from urllib.parse import urlsplit

from django.db import IntegrityError, transaction
from django.utils.translation import gettext as _

from rssphaser.articles.building import article_fields, bounded_item
from rssphaser.articles.models import Article
from rssphaser.core.hashing import sha256_hex
from rssphaser.sources.adapters.base import NormalizedItem
from rssphaser.sources.adapters.common import MAX_TEXT_LENGTH
from rssphaser.sources.content import canonical_url, safe_link, sanitize_html
from rssphaser.sources.errors import FetchError
from rssphaser.sources.http import HttpResult, SafeHttpClient
from rssphaser.sources.models import Source

LINK_SOURCE_KIND = "link"
LINK_TIMEOUT_SECONDS = 10
LINK_MAX_BYTES = 2 * 1024 * 1024
LINK_FETCH_KEY = sha256_hex("added-by-link")


class LinkError(Exception):
    """Why a link could not be added; the message is fit to show to the person."""


def make_client() -> SafeHttpClient:
    """The client for fetching a linked page; tests replace this function."""
    return SafeHttpClient(max_bytes=LINK_MAX_BYTES, total_timeout=LINK_TIMEOUT_SECONDS)


def link_source() -> Source:
    """The one source holding every article added by link, created on first use."""
    source, _created = Source.objects.get_or_create(
        fetch_key=LINK_FETCH_KEY, defaults={"kind": LINK_SOURCE_KIND, "config": {}}
    )
    return source


def article_for_link(url: str, *, http: SafeHttpClient | None = None) -> Article:
    """The article for a web address: the stored one, else the page fetched and stored."""
    url = _checked_url(url)
    source = link_source()
    dedup_id = sha256_hex(canonical_url(url))
    existing = Article.objects.filter(source=source, dedup_id=dedup_id).first()
    if existing is not None:
        return existing
    result = _fetch(url, http or make_client())  # outside any transaction: it can take seconds
    item = _item_from_page(url, dedup_id, result)
    return _store(source, item)


def _checked_url(url: str) -> str:
    url = url.strip()
    if not safe_link(url):
        raise LinkError(_("Enter a web address that starts with http:// or https://."))
    if urlsplit(url).username is not None:
        raise LinkError(_("Web addresses with a user name or password are not accepted."))
    return url


def _fetch(url: str, http: SafeHttpClient) -> HttpResult:
    """The page, for any 2xx answer. FetchError messages name the host and the reason but never
    the rest of the address, so they are shown as they are."""
    try:
        result = http.get(url)
    except FetchError as error:
        raise LinkError(
            _("The page could not be fetched: %(reason)s") % {"reason": error}
        ) from error
    if not 200 <= result.status < 300:
        raise LinkError(_("The page answered with status %(status)s.") % {"status": result.status})
    return result


class _PageDetails(HTMLParser):
    """Reads the title and the description a page announces about itself."""

    def __init__(self):
        super().__init__()
        self.meta: dict[str, str] = {}
        self._title_parts: list[str] = []
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        elif tag == "meta":
            self._remember_meta(dict(attrs))

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self._title_parts.append(data)

    def _remember_meta(self, attributes: dict) -> None:
        name = (attributes.get("property") or attributes.get("name") or "").lower()
        content = attributes.get("content") or ""
        if name and content:
            self.meta.setdefault(name, content)

    @property
    def title_tag(self) -> str:
        return _one_line("".join(self._title_parts))

    def first_meta(self, *names: str) -> str:
        for name in names:
            if self.meta.get(name):
                return _one_line(self.meta[name])
        return ""


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _is_html(result: HttpResult) -> bool:
    return "html" in result.headers.get("content-type", "").lower()


def _item_from_page(url: str, dedup_id: str, result: HttpResult) -> NormalizedItem:
    title, summary = url, ""
    if _is_html(result):
        details = _PageDetails()
        details.feed(result.body.decode("utf-8", errors="replace"))
        title = details.first_meta("og:title") or details.title_tag or url
        # Cut before escaping, so a huge description cannot fill the article's text and html.
        summary = details.first_meta("og:description", "description")[:MAX_TEXT_LENGTH]
    html = ""
    if summary:
        html = sanitize_html(f"<p>{escape(summary)}</p>")
    return NormalizedItem(dedup_id=dedup_id, title=title, link=url, html=html, text=summary)


def _store(source: Source, item: NormalizedItem) -> Article:
    bounded = bounded_item(item)
    fields = article_fields(bounded)
    try:
        with transaction.atomic():
            return Article.objects.create(source=source, dedup_id=bounded.dedup_id, **fields)
    except IntegrityError:
        # Someone added the same link a moment ago; theirs is the article.
        return Article.objects.get(source=source, dedup_id=bounded.dedup_id)
