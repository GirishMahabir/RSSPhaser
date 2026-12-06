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
    minutes = max(interval_minutes, minimum_minutes)
    if failures:
        minutes = min(minutes * 2**failures, MAX_BACKOFF_MINUTES)
    if retry_after_seconds is not None:
        minutes = max(minutes, retry_after_seconds / 60)
    return now + timedelta(minutes=minutes * (1 + jitter))
