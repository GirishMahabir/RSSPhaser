"""HTTP helpers shared by the adapters, so no adapter depends on another."""

from rssphaser.sources.http import HttpResult

ERROR_STATUS_START = 400


def retry_after_seconds(result: HttpResult) -> int | None:
    """The Retry-After delay in seconds; an HTTP date or anything else is ignored."""
    value = result.headers.get("retry-after", "").strip()
    if value.isascii() and value.isdigit():
        return int(value)
    return None
