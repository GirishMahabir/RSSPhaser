from datetime import UTC, datetime, timedelta

import pytest

from rssphaser.sources.scheduling import next_poll_at

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("interval", "minimum", "failures", "retry_after", "jitter", "expected_minutes"),
    [
        (15, 5, 0, None, 0.0, 15),  # success: the interval
        (2, 5, 0, None, 0.0, 5),  # the adapter minimum wins over a shorter interval
        (15, 5, 1, None, 0.0, 30),
        (15, 5, 2, None, 0.0, 60),
        (15, 5, 10, None, 0.0, 360),  # capped at six hours
        (720, 5, 0, None, 0.0, 720),  # success: an interval above the cap is kept
        (1440, 5, 1, None, 0.0, 1440),  # the cap never makes a source poll sooner than usual
        (300, 5, 1, None, 0.0, 360),
        (15, 5, 1, 7200, 0.0, 120),  # a longer Retry-After wins
        (15, 5, 1, 60, 0.0, 30),  # a shorter Retry-After is ignored
        (15, 5, 1, 2_000_000_000, 0.0, 1440),  # Retry-After is capped at a day
        (15, 5, 0, None, 0.1, 16.5),  # jitter stretches the delay
    ],
)
def test_next_poll_at(interval, minimum, failures, retry_after, jitter, expected_minutes):
    result = next_poll_at(
        now=NOW,
        interval_minutes=interval,
        minimum_minutes=minimum,
        failures=failures,
        retry_after_seconds=retry_after,
        jitter=jitter,
    )
    assert result == NOW + timedelta(minutes=expected_minutes)
