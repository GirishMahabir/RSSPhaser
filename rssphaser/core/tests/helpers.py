"""Shared by the core tests."""

from rssphaser.sources.models import Source


def make_source(number=1, *, failures=0, polled_at=None, url=None):
    """A source; by default its address carries credentials, so tests show they are masked."""
    return Source.objects.create(
        kind="rss",
        config={},
        fetch_key=f"key-{number}",
        display_url=url or f"https://user:secret@example.com/feed{number}?token=abc",
        consecutive_failures=failures,
        last_polled_at=polled_at,
        last_error="timeout" if failures else "",
    )
