"""When a source is polled next."""

from datetime import datetime, timedelta

MAX_BACKOFF_MINUTES = 360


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
    server's Retry-After, stretched by ``jitter`` (0 to 0.1) so sources do not poll in step."""
    base = max(interval_minutes, minimum_minutes)
    minutes = base
    if failures:
        # The cap limits the back-off; it never makes a source poll sooner than its interval.
        cap = max(MAX_BACKOFF_MINUTES, base)
        minutes = min(base * 2**failures, cap)
    if retry_after_seconds is not None:
        minutes = max(minutes, retry_after_seconds / 60)
    return now + timedelta(minutes=minutes * (1 + jitter))
