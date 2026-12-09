"""Helpers for the text and links of fetched items: sanitizing, text, link safety, canonical
URLs, content hashes and identifiers.

The pipeline stores what ``sanitize_html`` and ``html_to_text`` return, and pages render links
only through ``safe_link``.
"""

import re
from html.parser import HTMLParser
from urllib.parse import SplitResult, parse_qsl, urlencode, urlsplit, urlunsplit

import nh3

from rssphaser.core.hashing import sha256_hex
from rssphaser.sources.url_safety import DEFAULT_PORTS

ALLOWED_TAGS = {
    "a", "abbr", "b", "blockquote", "br", "code", "em", "h1", "h2", "h3", "h4", "h5", "h6",
    "i", "img", "li", "ol", "p", "pre", "strong", "table", "tbody", "td", "th", "thead", "tr",
    "ul",
}  # fmt: skip
ALLOWED_ATTRIBUTES = {"a": {"href", "title"}, "img": {"src", "alt", "title"}}
ALLOWED_URL_SCHEMES = {"http", "https"}

TRACKING_PARAMETERS = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid"})
TRACKING_PREFIX = "utm_"

# Fixed patterns, never built from user input. GHSA ids use a restricted alphabet.
IDENTIFIER_PATTERN = re.compile(
    r"\b(?P<cve>CVE-\d{4}-\d{4,})\b|\b(?P<ghsa>GHSA(?:-[23456789cfghjmpqrvwx]{4}){3})\b",
    re.IGNORECASE,
)
MAX_IDENTIFIERS = 50


def sanitize_html(html: str) -> str:
    """Return ``html`` reduced to a small allow-list of tags, attributes and http(s) links."""
    return nh3.clean(
        html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        url_schemes=ALLOWED_URL_SCHEMES,
        link_rel="noopener noreferrer",
    )


class _TextCollector(HTMLParser):
    """Collects the text of a page, with a space at every tag so words never run together."""

    SKIPPED_TAGS = frozenset({"script", "style"})

    def __init__(self):
        super().__init__()  # convert_charrefs is on, so entities arrive decoded
        self.pieces: list[str] = []
        self.skipped_depth = 0

    def handle_starttag(self, tag, attrs):
        self.pieces.append(" ")
        if tag in self.SKIPPED_TAGS:
            self.skipped_depth += 1

    def handle_endtag(self, tag):
        self.pieces.append(" ")
        if tag in self.SKIPPED_TAGS and self.skipped_depth > 0:
            self.skipped_depth -= 1

    def handle_data(self, data):
        if self.skipped_depth == 0:
            self.pieces.append(data)


def html_to_text(html: str) -> str:
    """Return the text of ``html`` with entities decoded and whitespace collapsed."""
    collector = _TextCollector()
    collector.feed(html)
    collector.close()
    return " ".join("".join(collector.pieces).split())


def safe_link(url: str) -> str:
    """Return ``url`` if it is an http(s) URL with a host and a valid port, else an empty string."""
    url = url.strip()
    try:
        parts = urlsplit(url)
        has_host = bool(parts.hostname)
        parts.port  # noqa: B018 - reading it raises ValueError for an invalid port
    except ValueError:
        return ""
    if parts.scheme.lower() not in ALLOWED_URL_SCHEMES or not has_host:
        return ""
    return url


def link_host(url: str) -> str:
    """The host of a link, lower-cased; empty when it has none."""
    return urlsplit(url).hostname or ""


def normalized_url_parts(url: str) -> SplitResult:
    """Split ``url`` with a lower-case scheme and host, no default port and no fragment."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"  # an IPv6 literal needs its brackets back
    netloc = host
    if parts.port is not None and parts.port != DEFAULT_PORTS.get(scheme):
        netloc = f"{host}:{parts.port}"
    if parts.username is not None:
        credentials = parts.netloc.rpartition("@")[0]
        netloc = f"{credentials}@{netloc}"
    return SplitResult(scheme, netloc, parts.path, parts.query, "")


def canonical_url(url: str) -> str:
    """Return ``url`` in a form where the same page always gives the same string."""
    parts = normalized_url_parts(url)
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    kept_pairs = [(name, value) for name, value in pairs if not _is_tracking_parameter(name)]
    query = urlencode(sorted(kept_pairs))
    return urlunsplit(parts._replace(query=query))


def _is_tracking_parameter(name: str) -> bool:
    lowered = name.lower()
    return lowered.startswith(TRACKING_PREFIX) or lowered in TRACKING_PARAMETERS


def content_hash(title: str, link: str, text: str) -> str:
    """SHA-256 hex digest of the parts of an item that identify its content."""
    return sha256_hex("\n".join([title, link, text]))


def normalize_identifier(raw: str) -> str | None:
    """A whole CVE or GHSA id in its stored form (CVE upper case, GHSA tail lower case), or None."""
    match = IDENTIFIER_PATTERN.fullmatch(raw.strip())
    if match is None:
        return None
    if match.group("cve"):
        return match.group("cve").upper()
    return "GHSA" + match.group("ghsa")[4:].lower()


def extract_identifiers(text: str) -> tuple[str, ...]:
    """Return the CVE and GHSA ids in ``text``, normalized, in order of first appearance."""
    found = {}
    for match in IDENTIFIER_PATTERN.finditer(text):
        found[normalize_identifier(match.group(0))] = None
    return tuple(found)[:MAX_IDENTIFIERS]
