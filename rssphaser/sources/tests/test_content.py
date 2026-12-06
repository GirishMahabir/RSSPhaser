from pathlib import Path

from rssphaser.sources.content import (
    canonical_url,
    content_hash,
    discover_feeds,
    extract_identifiers,
    html_to_text,
    safe_link,
    sanitize_html,
    url_hash,
)

FIXTURES = Path(__file__).parent / "fixtures"


def test_sanitize_html_removes_scripts_and_event_handlers():
    html = '<p onclick="evil()">Hi</p><script>alert(1)</script>'
    assert sanitize_html(html) == "<p>Hi</p>"


def test_sanitize_html_drops_javascript_links_and_adds_rel():
    html = '<a href="javascript:alert(1)">bad</a><a href="https://example.org/">good</a>'
    cleaned = sanitize_html(html)
    assert "javascript" not in cleaned
    assert 'href="https://example.org/"' in cleaned
    assert 'rel="noopener noreferrer"' in cleaned


def test_sanitize_html_drops_tags_outside_the_allow_list():
    assert sanitize_html("<iframe src='https://x.example'></iframe><b>ok</b>") == "<b>ok</b>"


def test_html_to_text_unescapes_and_collapses_whitespace():
    assert html_to_text("<p>a &amp; b</p>") == "a & b"
    assert html_to_text("<p>a\n\n   b</p><script>x()</script>") == "a b"


def test_html_to_text_separates_words_at_tag_boundaries():
    assert html_to_text("<p>exim</p><p>rce</p>") == "exim rce"
    assert html_to_text("a<br>b") == "a b"
    assert html_to_text("ex<b>im</b>") == "ex im"


def test_html_to_text_leaves_out_script_and_style_content():
    html = "<style>p { color: red }</style><p>a</p><script>var x = 1;</script>b"
    assert html_to_text(html) == "a b"


def test_safe_link_accepts_only_http_and_https():
    assert safe_link("javascript:alert(1)") == ""
    assert safe_link("data:text/html,x") == ""
    assert safe_link("") == ""
    assert safe_link("https://example.org/a") == "https://example.org/a"
    assert safe_link("  http://example.org/a ") == "http://example.org/a"


def test_safe_link_rejects_addresses_it_cannot_parse():
    assert safe_link("http://[bad/") == ""
    assert safe_link("http://example.org:99999/") == ""
    assert safe_link("https:///no-host") == ""


def test_canonical_url_normalizes():
    url = "HTTPS://Example.org:443/a?b=2&utm_source=x&a=1#frag"
    assert canonical_url(url) == "https://example.org/a?a=1&b=2"


def test_canonical_url_keeps_other_ports_and_drops_tracking_parameters():
    url = "http://Example.org:8080/p?fbclid=1&gclid=2&mc_cid=3&mc_eid=4&q=x"
    assert canonical_url(url) == "http://example.org:8080/p?q=x"


def test_canonical_url_drops_default_http_port_and_keeps_blank_values():
    assert canonical_url("http://example.org:80/p?flag=&z=1") == "http://example.org/p?flag=&z=1"


def test_url_hash_is_sha256_hex():
    expected = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert url_hash("abc") == expected


def test_content_hash_joins_with_newlines():
    expected = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    assert content_hash("a", "b", "c") != expected
    assert content_hash("a", "b", "c") == url_hash("a\nb\nc")


def test_extract_identifiers_finds_cve_and_ghsa():
    found = extract_identifiers("cve-2026-12345 and GHSA-4FGH-6PQR-7VWX")
    assert found == ("CVE-2026-12345", "GHSA-4fgh-6pqr-7vwx")


def test_extract_identifiers_keeps_first_appearance_order_without_repeats():
    text = "GHSA-cccc-ffff-gggg CVE-2026-0001 CVE-2026-0001 CVE-2025-99999"
    assert extract_identifiers(text) == ("GHSA-cccc-ffff-gggg", "CVE-2026-0001", "CVE-2025-99999")


def test_extract_identifiers_ignores_near_misses():
    assert extract_identifiers("CVE-26-1 xCVE-2026-12345 GHSA-1111-2222-3333") == ()


def test_extract_identifiers_stops_at_fifty():
    text = " ".join(f"CVE-2026-{number:05d}" for number in range(60))
    assert len(extract_identifiers(text)) == 50


def test_discover_feeds_resolves_dedupes_and_skips_unsafe_links():
    html = (FIXTURES / "page_with_feeds.html").read_text()
    assert discover_feeds(html, "https://example.org/blog/") == [
        "https://example.org/feed.xml",
        "https://example.org/atom.xml",
    ]


def test_discover_feeds_returns_at_most_ten():
    links = "".join(
        f'<link rel="alternate" type="application/rss+xml" href="/f{number}.xml">'
        for number in range(15)
    )
    assert len(discover_feeds(links, "https://example.org/")) == 10
