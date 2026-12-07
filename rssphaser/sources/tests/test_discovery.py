from pathlib import Path

from rssphaser.sources.discovery import announced_feeds

FIXTURES = Path(__file__).parent / "fixtures"


def test_announced_feeds_resolves_dedupes_and_skips_unsafe_links():
    html = (FIXTURES / "page_with_feeds.html").read_text()
    assert announced_feeds(html, "https://example.org/blog/") == [
        "https://example.org/feed.xml",
        "https://example.org/atom.xml",
    ]


def test_announced_feeds_returns_at_most_ten():
    links = "".join(
        f'<link rel="alternate" type="application/rss+xml" href="/f{number}.xml">'
        for number in range(15)
    )
    assert len(announced_feeds(links, "https://example.org/")) == 10
