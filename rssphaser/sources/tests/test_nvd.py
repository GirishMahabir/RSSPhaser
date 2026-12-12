import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.exceptions import ValidationError
from django.test import override_settings

from rssphaser.sources.adapters import get_adapter
from rssphaser.sources.adapters.nvd import (
    DELAY_WITHOUT_KEY,
    MAX_WINDOW,
    MIN_WINDOW,
    NVD_PACER,
    RATE_LIMIT_WAIT_SECONDS,
    NvdAdapter,
    RequestPacer,
)
from rssphaser.sources.errors import ResponseTooLargeError
from rssphaser.sources.http import HttpResult
from rssphaser.sources.tests.helpers import FakeHttp

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"


class FakeSource:
    def __init__(self, config=None, cursor=None):
        self.config = config or {}
        self.cursor = cursor or {}


def page(name, status=200, headers=None):
    return HttpResult(status, headers or {}, (FIXTURES / name).read_bytes(), URL)


def reply(status, headers=None, body=b"{}"):
    return HttpResult(status, headers or {}, body, URL)


def query_of(call):
    return {name: values[0] for name, values in parse_qs(urlsplit(call["url"]).query).items()}


def make_adapter():
    return NvdAdapter(clock=lambda: NOW, pacer=RequestPacer(sleep=lambda seconds: None))


def fetch(*results, cursor=None, config=None, error=None):
    http = FakeHttp(*results, error=error)
    result = make_adapter().fetch(FakeSource(config, cursor), http)
    return result, http


def test_adapter_is_registered_with_its_metadata():
    registered = get_adapter("nvd")
    assert isinstance(registered, NvdAdapter)
    assert registered.label == "NVD CVE API"
    assert registered.minimum_interval_minutes == 60
    assert registered.sample_config == {"severity": "critical"}


def test_canonical_config():
    assert make_adapter().canonical_config({"severity": ""}) == {}
    assert make_adapter().canonical_config({"severity": "high"}) == {"severity": "high"}
    with pytest.raises(ValidationError):
        make_adapter().canonical_config({"severity": "urgent"})


def test_first_poll_asks_for_the_last_7_days():
    result, http = fetch(page("nvd_halved_window.json"))
    query = query_of(http.calls[0])
    assert query["lastModStartDate"] == "2026-11-29T12:00:00+00:00"
    assert query["lastModEndDate"] == "2026-12-06T12:00:00+00:00"
    assert query["resultsPerPage"] == "500"
    assert query["startIndex"] == "0"
    assert result.state == {"window_start": NOW.isoformat()}


def test_window_never_longer_than_120_days():
    start = NOW - timedelta(days=200)
    result, http = fetch(page("nvd_halved_window.json"), cursor={"window_start": start.isoformat()})
    assert query_of(http.calls[0])["lastModEndDate"] == (start + MAX_WINDOW).isoformat(
        timespec="seconds"
    )
    assert result.state == {"window_start": (start + MAX_WINDOW).isoformat()}


def test_two_pages_followed_and_cursor_advances_to_window_end():
    result, http = fetch(page("nvd_window_page1.json"), page("nvd_window_page2.json"))
    assert [query_of(call)["startIndex"] for call in http.calls] == ["0", "2"]
    assert [item.dedup_id for item in result.items] == [
        "CVE-2026-3001",
        "CVE-2026-3002",
        "CVE-2026-3003",
    ]
    assert len(result.severity_facts) == 3
    assert result.state == {"window_start": NOW.isoformat()}


def test_window_retried_when_total_changes_mid_window():
    cursor = {"window_start": (NOW - timedelta(days=1)).isoformat()}
    result, _http = fetch(
        page("nvd_window_page1.json"), page("nvd_total_changed.json"), cursor=cursor
    )
    assert len(result.items) == 3
    assert result.state == cursor


def test_large_window_is_halved():
    start = NOW - timedelta(days=4)
    result, http = fetch(
        page("nvd_too_many.json"),
        page("nvd_halved_window.json"),
        cursor={"window_start": start.isoformat()},
    )
    halved_end = start + timedelta(days=2)
    assert query_of(http.calls[1])["lastModEndDate"] == halved_end.isoformat(timespec="seconds")
    assert result.state == {"window_start": halved_end.isoformat()}
    assert [item.dedup_id for item in result.items] == ["CVE-2026-3004"]


def test_smallest_window_is_read_whole_whatever_the_total():
    start = NOW - MIN_WINDOW
    pages = [page("nvd_too_many.json") for _number in range(12)]
    result, http = fetch(*pages, cursor={"window_start": start.isoformat()})
    assert len(http.calls) == 12  # 6000 results in pages of 500, all of them fetched
    assert result.status == "ok"


def test_severity_filter_sent_upper_case():
    _result, http = fetch(page("nvd_halved_window.json"), config={"severity": "high"})
    assert query_of(http.calls[0])["cvssV3Severity"] == "HIGH"


def test_no_severity_filter_by_default():
    _result, http = fetch(page("nvd_halved_window.json"))
    assert "cvssV3Severity" not in query_of(http.calls[0])


def test_key_header_only_when_set():
    with override_settings(NVD_API_KEY=""):
        _result, http = fetch(page("nvd_halved_window.json"))
    assert not http.calls[0]["headers"]
    with override_settings(NVD_API_KEY="the-key"):
        _result, http = fetch(page("nvd_halved_window.json"))
    assert http.calls[0]["headers"] == {"apiKey": "the-key"}


@override_settings(NVD_API_KEY="the-key")
def test_key_never_in_error_text():
    for results in ([reply(403)], [reply(500)], [reply(200, body=b"nope")]):
        result, _http = fetch(*results)
        assert result.status == "error"
        assert "the-key" not in result.error


@pytest.mark.parametrize(
    ("status", "headers", "wait"),
    [
        (403, {}, RATE_LIMIT_WAIT_SECONDS),
        (429, {"retry-after": "120"}, 120),
        (503, {}, RATE_LIMIT_WAIT_SECONDS),
    ],
)
def test_rate_limit_answer_is_an_error_with_a_wait_and_keeps_the_cursor(status, headers, wait):
    result, _http = fetch(reply(status, headers))
    assert result.status == "error"
    assert result.error == f"NVD rate limit or refusal (HTTP {status})"
    assert result.retry_after_seconds == wait
    assert result.state == {}


def test_other_http_error_uses_retry_after():
    result, _http = fetch(reply(500, {"retry-after": "30"}))
    assert (result.error, result.retry_after_seconds) == ("HTTP 500", 30)


def test_two_sources_share_one_pacer():
    now = [100.0]
    sleeps = []
    pacer = RequestPacer(sleep=sleeps.append, clock=lambda: now[0])
    adapter = NvdAdapter(clock=lambda: NOW, pacer=pacer)
    for _source in range(2):
        http = FakeHttp(page("nvd_halved_window.json"))
        adapter.fetch(FakeSource(), http)
    assert sleeps == [DELAY_WITHOUT_KEY]


def test_the_default_pacer_is_the_shared_one():
    assert NvdAdapter()._pacer is NVD_PACER


def test_oversized_page_is_an_error():
    result, _http = fetch(error=ResponseTooLargeError("response too large"))
    assert result.status == "error"
    assert result.state == {}


def test_not_a_cve_page_is_an_error():
    body = json.dumps({"vulnerabilities": []}).encode()
    result, _http = fetch(reply(200, body=body))
    assert result.error == "NVD sent a response that is not a CVE page"


def test_unreadable_record_is_counted():
    body = json.loads((FIXTURES / "nvd_halved_window.json").read_text())
    body["vulnerabilities"].append({"cve": {"no_id": True}})
    result, _http = fetch(reply(200, body=json.dumps(body).encode()))
    assert (len(result.items), result.skipped_items) == (1, 1)
