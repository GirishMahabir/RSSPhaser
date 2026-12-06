import io
from pathlib import Path
from unittest import mock

import pytest
from django.core.exceptions import ValidationError

from rssphaser.sources.adapters import get_adapter
from rssphaser.sources.adapters.rss import RssAdapter, normalize_entry
from rssphaser.sources.errors import FetchTimeoutError
from rssphaser.sources.http import HttpResult

FIXTURES = Path(__file__).parent / "fixtures"
GUID_HASH = "598b3f80a88e5f761a68204ed038b68ea44cf1cf85f9acce77562449b0aa80dc"
LINK_TITLE_HASH = "a6b43909321a82c0530ba81d66550d0933e7d17414650a52981d684c3ba50f0f"


class FakeHttp:
    """Stands in for SafeHttpClient: returns one prepared result and records the request."""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def get(self, url, *, etag=None, last_modified=None, headers=None):
        self.calls.append({"url": url, "etag": etag, "last_modified": last_modified})
        if self.error:
            raise self.error
        return self.result


class FakeSource:
    def __init__(self, url="https://example.org/feed.xml", etag="", last_modified=""):
        self.config = {"url": url}
        self.etag = etag
        self.last_modified = last_modified


def response(body=b"", status=200, headers=None):
    return HttpResult(
        status=status, headers=headers or {}, body=body, final_url="https://example.org/feed.xml"
    )


def fixture_response(name, headers=None):
    return response((FIXTURES / name).read_bytes(), headers=headers)


adapter = RssAdapter()


def test_rss_adapter_is_registered():
    assert isinstance(get_adapter("rss"), RssAdapter)
    assert adapter.kind == "rss"
    assert adapter.label == "RSS or Atom feed"
    assert adapter.minimum_interval_minutes == 5


def test_dedup_id_uses_guid_exactly_like_v1():
    items = adapter.fetch(FakeSource(), FakeHttp(fixture_response("rss2.xml"))).items
    assert items[0].dedup_id == GUID_HASH


def test_dedup_id_without_guid_uses_raw_link_and_title():
    items = adapter.fetch(FakeSource(), FakeHttp(fixture_response("no_guid.xml"))).items
    assert items[0].dedup_id == LINK_TITLE_HASH


def test_dedup_id_uses_the_raw_link_not_the_cleaned_one():
    item = normalize_entry({"link": "javascript:x", "title": "T"})
    assert item.link == ""
    assert item.dedup_id != normalize_entry({"link": "", "title": "T"}).dedup_id


def test_rss2_fixture_is_normalized():
    result = adapter.fetch(FakeSource(), FakeHttp(fixture_response("rss2.xml")))
    first, second = result.items
    assert result.status == "ok"
    assert first.title == "First advisory"
    assert first.link == "https://example.org/first"
    assert first.published.isoformat() == "2026-06-01T12:00:00+00:00"
    assert first.text == "Fixes CVE-2026-12345 & more."
    assert first.html == "<p>Fixes CVE-2026-12345 &amp; more.</p>"
    assert first.identifiers == ("CVE-2026-12345",)
    assert second.title == "Second advisory"
    assert second.text == "Plain text summary."


def test_atom_fixture_prefers_content_over_summary():
    item = adapter.fetch(FakeSource(), FakeHttp(fixture_response("atom.xml"))).items[0]
    assert item.title == "Atom entry"
    assert item.link == "https://example.org/atom-entry"
    assert item.author == "Bob"
    assert item.published.isoformat() == "2026-06-03T10:00:00+00:00"
    assert item.text == "Body with bold"


def test_entry_without_dates_has_no_published_time():
    assert normalize_entry({"title": "T"}).published is None


def test_state_keeps_etag_and_last_modified_from_the_response():
    headers = {"etag": '"abc"', "last-modified": "Mon, 01 Jun 2026 12:00:00 GMT"}
    result = adapter.fetch(FakeSource(), FakeHttp(fixture_response("rss2.xml", headers)))
    assert result.state == {"etag": '"abc"', "last_modified": "Mon, 01 Jun 2026 12:00:00 GMT"}


def test_fetch_sends_the_conditional_headers():
    http = FakeHttp(fixture_response("rss2.xml"))
    adapter.fetch(FakeSource(etag='"abc"', last_modified="yesterday"), http)
    assert http.calls == [
        {"url": "https://example.org/feed.xml", "etag": '"abc"', "last_modified": "yesterday"}
    ]


def test_fetch_sends_no_conditional_headers_for_a_new_source():
    http = FakeHttp(fixture_response("rss2.xml"))
    adapter.fetch(FakeSource(), http)
    assert http.calls[0]["etag"] is None
    assert http.calls[0]["last_modified"] is None


def test_not_modified():
    result = adapter.fetch(FakeSource(), FakeHttp(response(status=304)))
    assert result.status == "not_modified"
    assert result.items == []


def test_http_error_with_retry_after_seconds():
    http = FakeHttp(response(status=500, headers={"retry-after": "120"}))
    result = adapter.fetch(FakeSource(), http)
    assert result.status == "error"
    assert result.error == "HTTP 500"
    assert result.retry_after_seconds == 120


@pytest.mark.parametrize("value", ["Wed, 21 Oct 2026 07:28:00 GMT", "soon", "-5", ""])
def test_retry_after_that_is_not_a_number_of_seconds_is_ignored(value):
    result = adapter.fetch(
        FakeSource(), FakeHttp(response(status=503, headers={"retry-after": value}))
    )
    assert result.retry_after_seconds is None


def test_http_error_without_retry_after():
    result = adapter.fetch(FakeSource(), FakeHttp(response(status=404)))
    assert result.error == "HTTP 404"
    assert result.retry_after_seconds is None


def test_malformed_feed_is_an_error():
    result = adapter.fetch(FakeSource(), FakeHttp(response(b"this is { not xml")))
    assert result.status == "error"
    assert result.error.startswith("malformed feed: ")


def test_html_page_instead_of_a_feed_is_an_error():
    result = adapter.fetch(FakeSource(), FakeHttp(response(b"<html><body>Hello</body></html>")))
    assert result.status == "error"
    assert result.error.startswith("malformed feed: ")


def test_truncated_feed_does_not_produce_an_empty_item():
    result = adapter.fetch(FakeSource(), FakeHttp(response(b"<rss><channel><item>")))
    assert result.items == []


def test_a_body_that_names_a_local_file_is_not_read_as_a_path():
    path = str(FIXTURES / "rss2.xml")
    result = adapter.fetch(FakeSource(), FakeHttp(response(path.encode())))
    assert result.items == []


def test_network_failure_becomes_an_error_result():
    http = FakeHttp(error=FetchTimeoutError("example.org: timed out"))
    result = adapter.fetch(FakeSource(), http)
    assert result.status == "error"
    assert result.error == "example.org: timed out"


def test_feedparser_only_ever_receives_a_stream_never_a_path_or_address():
    http = FakeHttp(fixture_response("rss2.xml"))
    with mock.patch("rssphaser.sources.adapters.rss.feedparser.parse") as parse:
        parse.return_value = mock.Mock(entries=[], bozo=False)
        adapter.fetch(FakeSource(), http)
    assert isinstance(parse.call_args.args[0], io.BytesIO)


def test_canonical_config_normalizes_the_address():
    config = adapter.canonical_config({"url": "  HTTPS://Example.ORG:443/feed.xml?x=1#top "})
    assert config == {"url": "https://example.org/feed.xml?x=1"}


@pytest.mark.parametrize(
    "url", ["", "ftp://example.org/feed", "example.org/feed", "https:///feed", "javascript:x"]
)
def test_canonical_config_rejects_other_addresses(url):
    with pytest.raises(ValidationError):
        adapter.canonical_config({"url": url})


def test_canonical_config_rejects_credentials_in_the_address():
    with pytest.raises(ValidationError) as caught:
        adapter.canonical_config({"url": "https://user:secret@example.org/feed.xml"})
    assert "Addresses with a user name or password are not supported." in str(caught.value)


def test_display_url_hides_the_query_string():
    shown = adapter.display_url({"url": "https://example.org/feed.xml?token=abc"})
    assert shown == "https://example.org/feed.xml"


def test_config_form_has_a_url_field():
    assert "url" in adapter.config_form_class().base_fields
