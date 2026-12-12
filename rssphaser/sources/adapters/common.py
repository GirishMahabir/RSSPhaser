"""HTTP, text and record helpers shared by the adapters, so no adapter depends on another."""

from datetime import timedelta
from html import escape
from json import JSONDecodeError, loads

from rssphaser.sources.adapters.base import FetchResult
from rssphaser.sources.content import sanitize_html
from rssphaser.sources.errors import FetchError
from rssphaser.sources.http import HttpResult, SafeHttpClient

ERROR_STATUS_START = 400
MAX_TEXT_LENGTH = 100_000
FIRST_POLL_LOOKBACK = timedelta(days=7)
NOT_MODIFIED = 304
SEVERITY_CHOICES = [(value, value) for value in ("", "low", "medium", "high", "critical")]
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


class UpstreamError(FetchError):
    """An upstream answer the adapter cannot use; carries an optional retry delay."""

    def __init__(self, message: str, retry_after_seconds: int | None = None):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


def error_result(error: FetchError) -> FetchResult:
    """The failed FetchResult for an error, with its retry delay when it has one."""
    return FetchResult("error", error=str(error), retry_after_seconds=error.retry_after_seconds)


def retry_after_seconds(result: HttpResult) -> int | None:
    """The Retry-After delay in seconds; an HTTP date or anything else is ignored."""
    value = result.headers.get("retry-after", "").strip()
    if value.isascii() and value.isdigit():
        return int(value)
    return None


def conditional_get(source, url: str, http: SafeHttpClient) -> HttpResult | FetchResult:
    """GET the url with the source's cache validators.

    Returns the response to read, or the final FetchResult when there is nothing to read: a failed
    fetch, an unchanged document, or an HTTP error."""
    try:
        result = http.get(url, etag=source.etag or None, last_modified=source.last_modified or None)
    except FetchError as error:
        return error_result(error)
    if result.status == NOT_MODIFIED:
        return FetchResult("not_modified")
    if result.status >= ERROR_STATUS_START:
        return FetchResult(
            "error", error=f"HTTP {result.status}", retry_after_seconds=retry_after_seconds(result)
        )
    return result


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
