"""When a source is polled next."""

from datetime import datetime, timedelta

MAX_BACKOFF_MINUTES = 360
# A server's Retry-After or rate-limit reset never parks a shared source longer than a day.
MAX_RETRY_AFTER_SECONDS = 24 * 60 * 60


def next_poll_at(
    *,
    now: datetime,
    interval_minutes: int,
    minimum_minutes: int,
    failures: int,
    retry_after_seconds: int | None,
    jitter: float,
) -> datetime:
    """The interval (at least the adapter minimum), backed off after failures, at least the
    server's Retry-After (up to a day), stretched by ``jitter`` (0 to 0.1) so sources do not
    poll in step."""
    base = max(interval_minutes, minimum_minutes)
    minutes = base
    if failures:
        # The cap limits the back-off; it never makes a source poll sooner than its interval.
        cap = max(MAX_BACKOFF_MINUTES, base)
        minutes = min(base * 2**failures, cap)
    if retry_after_seconds is not None:
        retry_after_minutes = min(retry_after_seconds, MAX_RETRY_AFTER_SECONDS) / 60
        minutes = max(minutes, retry_after_minutes)
    return now + timedelta(minutes=minutes * (1 + jitter))
