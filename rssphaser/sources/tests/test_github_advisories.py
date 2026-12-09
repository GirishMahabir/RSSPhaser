import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from django.core.exceptions import ValidationError
from django.test import override_settings

from rssphaser.sources.adapters import get_adapter
from rssphaser.sources.adapters.base import SeverityFact
from rssphaser.sources.adapters.github_advisories import GitHubAdvisoriesAdapter
from rssphaser.sources.errors import FetchTimeoutError
from rssphaser.sources.http import HttpResult

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
PAGE_2_URL = "https://api.github.com/advisories?per_page=100&after=cursor2"
NEXT_LINK = f'<{PAGE_2_URL}>; rel="next", <https://api.github.com/advisories?page=9>; rel="last"'


class FakeHttp:
    """Stands in for SafeHttpClient: answers with prepared results in order, records requests."""

    def __init__(self, *results, error=None):
        self.results = list(results)
        self.error = error
        self.calls = []

    def get(self, url, *, etag=None, last_modified=None, headers=None):
        self.calls.append({"url": url, "headers": headers})
        if self.error:
            raise self.error
        return self.results.pop(0)


class FakeSource:
    def __init__(self, config=None, cursor=None):
        self.config = config or {"type": "reviewed", "severity": "high"}
        self.cursor = cursor or {}


def page(name, status=200, headers=None):
    body = (FIXTURES / name).read_bytes()
    return HttpResult(status, headers or {}, body, "https://api.github.com/advisories")


def error_response(status, headers):
    return HttpResult(status, headers, b'{"message": "no"}', "https://api.github.com/advisories")


def query_of(url):
    return {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}


adapter = GitHubAdvisoriesAdapter(clock=lambda: NOW)


def test_adapter_is_registered_with_its_metadata():
    registered = get_adapter("github_advisories")
    assert isinstance(registered, GitHubAdvisoriesAdapter)
    assert registered.label == "GitHub Security Advisories"
    assert registered.minimum_interval_minutes == 30


def test_canonical_config_defaults_the_type_and_drops_empty_values():
    config = adapter.canonical_config({"ecosystem": "", "severity": "high", "type": ""})
    assert config == {"type": "reviewed", "severity": "high"}


def test_canonical_config_keeps_every_given_value():
    raw = {"ecosystem": "npm", "severity": "critical", "type": "malware"}
    assert adapter.canonical_config(raw) == raw


@pytest.mark.parametrize("raw", [{}, {"type": "reviewed"}, {"ecosystem": "", "severity": ""}])
def test_canonical_config_requires_an_ecosystem_or_a_severity(raw):
    with pytest.raises(ValidationError):
        adapter.canonical_config(raw)


@pytest.mark.parametrize(
    "raw",
    [
        {"ecosystem": "cobol"},
        {"severity": "urgent"},
        {"severity": "high", "type": "everything"},
    ],
)
def test_canonical_config_refuses_unknown_choices(raw):
    with pytest.raises(ValidationError):
        adapter.canonical_config(raw)


def test_display_url_has_no_query():
    config = {"type": "reviewed", "severity": "high"}
    assert adapter.display_url(config) == "https://api.github.com/advisories"


def test_first_request_sends_the_filters_and_headers_without_a_token():
    http = FakeHttp(page("github_page1.json"))
    source = FakeSource({"type": "malware", "ecosystem": "npm", "severity": "high"})
    with override_settings(GITHUB_TOKEN=""):
        adapter.fetch(source, http)
    request = http.calls[0]
    assert request["url"].startswith("https://api.github.com/advisories?")
    assert query_of(request["url"]) == {
        "type": "malware",
        "ecosystem": "npm",
        "severity": "high",
        "sort": "updated",
        "direction": "desc",
        "per_page": "100",
    }
    assert request["headers"] == {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def test_token_header_is_sent_only_when_a_token_is_set():
    http = FakeHttp(page("github_page1.json"))
    with override_settings(GITHUB_TOKEN="ghp_secret"):
        adapter.fetch(FakeSource(), http)
    assert http.calls[0]["headers"]["Authorization"] == "Bearer ghp_secret"


def test_two_pages_are_followed_through_the_link_header():
    http = FakeHttp(
        page("github_page1.json", headers={"link": NEXT_LINK}), page("github_page2.json")
    )
    cursor = {"updated_since": "2026-10-01T00:00:00+00:00"}
    result = adapter.fetch(FakeSource(cursor=cursor), http)
    assert [call["url"] for call in http.calls][1] == PAGE_2_URL
    assert [item.dedup_id for item in result.items] == [
        "GHSA-cfgh-2345-vwxm",
        "GHSA-hjmp-6789-qrvw",
        "GHSA-jjmm-2222-ppqq",
        "GHSA-rrvv-3333-wwxx",
    ]
    assert result.status == "ok"


def test_a_next_link_to_another_host_is_refused_and_the_token_never_leaves():
    forged = '<https://evil.example/advisories?after=x>; rel="next"'
    http = FakeHttp(page("github_page1.json", headers={"link": forged}))
    with override_settings(GITHUB_TOKEN="ghp_secret"):
        result = adapter.fetch(FakeSource(), http)
    assert result.status == "error"
    assert "ghp_secret" not in result.error
    assert len(http.calls) == 1


def test_at_most_five_pages_are_fetched():
    pages = [page("github_page1.json", headers={"link": NEXT_LINK}) for _ in range(6)]
    http = FakeHttp(*pages)
    adapter.fetch(FakeSource(), http)
    assert len(http.calls) == 5


def test_paging_stops_at_the_first_advisory_not_newer_than_the_cursor():
    http = FakeHttp(
        page("github_page1.json", headers={"link": NEXT_LINK}), page("github_page2.json")
    )
    cursor = {"updated_since": "2026-12-04T09:00:00+00:00"}
    result = adapter.fetch(FakeSource(cursor=cursor), http)
    assert [item.dedup_id for item in result.items] == ["GHSA-cfgh-2345-vwxm"]
    assert len(http.calls) == 1
    assert result.state == {"updated_since": "2026-12-05T10:00:00+00:00"}


def test_the_cursor_is_unchanged_when_nothing_is_new():
    http = FakeHttp(page("github_page1.json"))
    cursor = {"updated_since": "2026-12-05T10:00:00+00:00"}
    result = adapter.fetch(FakeSource(cursor=cursor), http)
    assert result.items == []
    assert result.state == cursor


def test_the_first_poll_looks_back_seven_days():
    # Page 2 holds a 2026-11-20 advisory, older than NOW minus 7 days (2026-11-29).
    http = FakeHttp(
        page("github_page1.json", headers={"link": NEXT_LINK}), page("github_page2.json")
    )
    result = adapter.fetch(FakeSource(), http)
    assert "GHSA-rrvv-3333-wwxx" not in [item.dedup_id for item in result.items]
    assert len(result.items) == 3


def test_malformed_advisories_are_skipped_and_counted():
    good = json.loads((FIXTURES / "github_page1.json").read_text())
    without_summary = {**good[0], "ghsa_id": "GHSA-2222-3333-4444", "summary": None}
    del without_summary["summary"]
    without_update_time = {**good[0], "ghsa_id": "GHSA-5555-6666-7777"}
    del without_update_time["updated_at"]
    advisories = [good[0], without_summary, "not an advisory", without_update_time, good[1]]
    body = json.dumps(advisories).encode()
    http = FakeHttp(HttpResult(200, {}, body, "https://api.github.com/advisories"))
    cursor = {"updated_since": "2026-10-01T00:00:00+00:00"}

    result = adapter.fetch(FakeSource(cursor=cursor), http)

    assert result.status == "ok"
    assert [item.dedup_id for item in result.items] == [good[0]["ghsa_id"], good[1]["ghsa_id"]]
    assert result.skipped_items == 3
    assert result.state == {"updated_since": "2026-12-05T10:00:00+00:00"}


def test_rate_limit_becomes_an_error_with_the_reset_delay():
    reset = int(NOW.timestamp()) + 600
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)}
    http = FakeHttp(error_response(403, headers))
    result = adapter.fetch(FakeSource(), http)
    assert result.status == "error"
    assert result.error == "GitHub rate limit reached"
    assert result.retry_after_seconds == 600


def test_rate_limit_wait_is_at_least_sixty_seconds():
    reset = int(NOW.timestamp()) + 5
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)}
    result = adapter.fetch(FakeSource(), FakeHttp(error_response(429, headers)))
    assert result.retry_after_seconds == 60


def test_other_http_errors_report_the_status_and_retry_after():
    result = adapter.fetch(FakeSource(), FakeHttp(error_response(502, {"retry-after": "120"})))
    assert result.error == "HTTP 502"
    assert result.retry_after_seconds == 120


def test_network_failures_become_error_results():
    http = FakeHttp(error=FetchTimeoutError("api.github.com: timed out"))
    result = adapter.fetch(FakeSource(), http)
    assert result.status == "error"
    assert result.error == "api.github.com: timed out"


def test_a_body_that_is_not_a_list_of_advisories_is_an_error():
    body = HttpResult(200, {}, b"<html>oops</html>", "https://api.github.com/advisories")
    result = adapter.fetch(FakeSource(), FakeHttp(body))
    assert result.status == "error"


def first_items():
    http = FakeHttp(
        page("github_page1.json", headers={"link": NEXT_LINK}), page("github_page2.json")
    )
    return adapter.fetch(FakeSource(), http).items


def test_item_mapping():
    item = first_items()[0]
    assert item.dedup_id == "GHSA-cfgh-2345-vwxm"
    assert item.title == "Prototype pollution in <b>lodash</b>"
    assert item.link == "https://github.com/advisories/GHSA-cfgh-2345-vwxm"
    assert item.author == "GitHub Advisory Database"
    assert item.published == datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    assert item.identifiers == ("GHSA-cfgh-2345-vwxm", "CVE-2026-1111")
    assert item.extra == {
        "severity": "high",
        "updated_at": "2026-12-05T10:00:00Z",
        "withdrawn": False,
        "cvss_score": 8.8,
    }


def test_item_text_lists_summary_description_severity_and_affected_packages():
    assert first_items()[0].text.splitlines() == [
        "Prototype pollution in <b>lodash</b>",
        "Merging untrusted input pollutes Object.prototype & breaks callers.",
        "Severity: high",
        "Affected: npm/lodash < 4.17.21 (fixed in 4.17.21)",
        "Affected: npm/lodash-es <= 4.17.20",
    ]


def test_item_html_is_escaped_paragraphs():
    html = first_items()[0].html
    assert "<p>Prototype pollution in &lt;b&gt;lodash&lt;/b&gt;</p>" in html
    assert "&amp; breaks callers" in html
    assert "<b>" not in html


def test_an_advisory_without_cve_description_or_cvss_still_maps():
    item = first_items()[1]
    assert item.identifiers == ("GHSA-hjmp-6789-qrvw",)
    assert item.text.splitlines() == ["Path traversal in example-pkg", "Severity: medium"]
    assert "cvss_score" not in item.extra


def test_a_withdrawn_advisory_is_flagged():
    item = first_items()[2]
    assert item.extra["withdrawn"] is True
    assert item.extra["severity"] == "low"
    assert "cvss_score" not in item.extra


def test_fixture_pages_are_valid_json_lists():
    for name in ("github_page1.json", "github_page2.json"):
        assert isinstance(json.loads((FIXTURES / name).read_text()), list)


def test_github_advisory_reports_severity_for_ghsa_and_cve():
    result = adapter.fetch(FakeSource(), FakeHttp(page("github_page1.json")))

    facts = result.severity_facts
    assert SeverityFact("GHSA-cfgh-2345-vwxm", "github", "high", Decimal("8.8")) in facts
    assert SeverityFact("CVE-2026-1111", "github", "high", Decimal("8.8")) in facts
    assert SeverityFact("GHSA-hjmp-6789-qrvw", "github", "medium", None) in facts
    assert {fact.origin for fact in facts} == {"github"}
    assert len(facts) == 3
