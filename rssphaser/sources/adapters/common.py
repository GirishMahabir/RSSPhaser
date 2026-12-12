"""HTTP, text and record helpers shared by the adapters, so no adapter depends on another."""

from datetime import timedelta
from html import escape
from json import JSONDecodeError, loads

from rssphaser.sources.content import sanitize_html
from rssphaser.sources.http import HttpResult

ERROR_STATUS_START = 400
MAX_TEXT_LENGTH = 100_000
FIRST_POLL_LOOKBACK = timedelta(days=7)
RATE_LIMIT_STATUSES = (403, 429)
NVD_DETAIL_URL = "https://nvd.nist.gov/vuln/detail/"
# The errors a malformed upstream record can raise while being read.
UNREADABLE_RECORD_ERRORS = (
    KeyError,
    IndexError,
    TypeError,
    ValueError,
    AttributeError,
    ArithmeticError,
)


def retry_after_seconds(result: HttpResult) -> int | None:
    """The Retry-After delay in seconds; an HTTP date or anything else is ignored."""
    value = result.headers.get("retry-after", "").strip()
    if value.isascii() and value.isdigit():
        return int(value)
    return None


def parse_json_body(result: HttpResult):
    """The response body as JSON, or None when it is not valid JSON."""
    try:
        return loads(result.body)
    except (JSONDecodeError, UnicodeDecodeError):
        return None


def paragraphs_html(paragraphs: list[str]) -> str:
    """The paragraphs as escaped, sanitized HTML: upstream text is never trusted as markup."""
    html = "".join(f"<p>{escape(paragraph)}</p>" for paragraph in paragraphs)
    return sanitize_html(html)
