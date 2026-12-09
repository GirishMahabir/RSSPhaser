import json
import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article, InboxItem, VulnerabilityInfo
from rssphaser.sources import adapters
from rssphaser.sources.adapters import get_adapter, register_adapter
from rssphaser.sources.adapters.base import KevFact, fetch_key
from rssphaser.sources.adapters.cisa_kev import (
    KEV_URL,
    CisaKevAdapter,
    kev_fact,
    normalize_entry,
)
from rssphaser.sources.errors import FetchTimeoutError
from rssphaser.sources.http import HttpResult
from rssphaser.sources.models import Source, Subscription
from rssphaser.sources.pipeline import poll_source
from rssphaser.sources.tests.helpers import FakeHttp

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
RECENT_IDS = ["CVE-2026-1001", "CVE-2026-1002"]
WITHIN_CAP_IDS = ["CVE-2026-0900", "CVE-2026-0905", *RECENT_IDS]
READABLE_ENTRIES = 6

adapter = CisaKevAdapter(clock=lambda: NOW)


class FakeSource:
    def __init__(self, cursor=None, etag="", last_modified=""):
        self.config = {}
        self.cursor = cursor or {}
        self.etag = etag
        self.last_modified = last_modified


def catalog_response(name="kev_catalog.json", status=200, headers=None):
    body = (FIXTURES / name).read_bytes()
    return HttpResult(status, headers or {}, body, KEV_URL)


def catalog_entries():
    return json.loads((FIXTURES / "kev_catalog.json").read_bytes())["vulnerabilities"]


def entry(cve_id):
    return next(item for item in catalog_entries() if item.get("cveID") == cve_id)


def fetch(cursor=None, name="kev_catalog.json"):
    return adapter.fetch(FakeSource(cursor), FakeHttp(catalog_response(name)))


def dedup_ids(result):
    return sorted(item.dedup_id for item in result.items)


def test_adapter_is_registered_with_its_metadata():
    registered = get_adapter("cisa_kev")
    assert isinstance(registered, CisaKevAdapter)
    assert registered.label == "CISA Known Exploited Vulnerabilities"
    assert registered.minimum_interval_minutes == 60
    assert registered.sample_config == {}
    assert registered.polled_without_subscription is True


def test_config_is_empty_and_shared():
    assert adapter.canonical_config({"anything": "ignored"}) == {}
    assert adapter.display_url({}) == KEV_URL
    assert fetch_key("cisa_kev", adapter.canonical_config({})) == fetch_key("cisa_kev", {})


def test_first_poll_returns_the_last_7_days_and_the_whole_catalog():
    http = FakeHttp(catalog_response())
    result = adapter.fetch(FakeSource(), http)
    assert result.status == "ok"
    assert dedup_ids(result) == RECENT_IDS
    assert len(result.kev_catalog) == READABLE_ENTRIES
    assert KevFact("CVE-2026-1001", date(2026, 12, 5), True) in result.kev_catalog
    assert result.state["since"] == "2026-11-29"
    assert http.calls[0]["url"] == KEV_URL


def test_later_poll_window_is_capped_at_30_days():
    result = fetch({"since": "2026-01-01"})
    assert dedup_ids(result) == sorted(WITHIN_CAP_IDS)
    assert "CVE-2026-0500" not in dedup_ids(result)
    assert result.state["since"] == "2026-11-06"


def test_later_poll_uses_the_cursor_when_it_is_newer_than_the_cap():
    result = fetch({"since": "2026-12-04"})
    assert dedup_ids(result) == ["CVE-2026-1001"]
    assert result.state["since"] == "2026-12-04"


def test_an_unusable_cursor_means_the_first_poll_window():
    result = fetch({"since": "yesterday"})
    assert dedup_ids(result) == RECENT_IDS


def test_validators_are_sent_and_remembered():
    headers = {"etag": '"abc"', "last-modified": "Fri, 05 Dec 2026 15:00:00 GMT"}
    http = FakeHttp(catalog_response(headers=headers))
    result = adapter.fetch(FakeSource(etag='"old"', last_modified="Thu"), http)
    assert (http.calls[0]["etag"], http.calls[0]["last_modified"]) == ('"old"', "Thu")
    assert result.state["etag"] == '"abc"'
    assert result.state["last_modified"] == "Fri, 05 Dec 2026 15:00:00 GMT"


def test_entry_mapping():
    item = normalize_entry(entry("CVE-2026-1001"))
    assert item.dedup_id == "CVE-2026-1001"
    assert item.title == "CVE-2026-1001: Example Gateway OS Command Injection Vulnerability"
    assert item.link == "https://nvd.nist.gov/vuln/detail/CVE-2026-1001"
    assert item.published == datetime(2026, 12, 5, tzinfo=UTC)
    assert item.author == "CISA KEV catalog"
    assert item.identifiers == ("CVE-2026-1001",)
    assert item.text.split("\n") == [
        "Example Gateway OS contains a command injection flaw & allows remote code execution.",
        "Actively exploited: in the CISA KEV catalog since 2026-12-05",
        "Affected: Example Corp Gateway <b>OS</b>",
        "Required action: Apply mitigations per vendor instructions or discontinue use.",
        "Due date: 2026-12-26",
        "Known ransomware campaign use: yes",
        "See https://example.test/advisory for details.",
    ]
    assert item.extra == {
        "kev_added_on": "2026-12-05",
        "kev_due_on": "2026-12-26",
        "ransomware": True,
        "vendor": "Example Corp",
        "product": "Gateway <b>OS</b>",
    }


def test_entry_html_is_escaped_paragraphs():
    item = normalize_entry(entry("CVE-2026-1001"))
    assert "<p>Affected: Example Corp Gateway &lt;b&gt;OS&lt;/b&gt;</p>" in item.html
    assert "<b>" not in item.html


def test_empty_notes_and_unknown_ransomware_leave_their_lines_out():
    item = normalize_entry(entry("CVE-2026-1002"))
    assert "ransomware" not in item.text
    assert item.text.split("\n")[-1] == "Due date: 2026-12-23"
    assert item.extra["ransomware"] is False


def test_ransomware_flag_only_for_known():
    assert kev_fact(entry("CVE-2026-1001")).ransomware is True
    assert kev_fact(entry("CVE-2026-1002")).ransomware is False
    other = {**entry("CVE-2026-1002"), "knownRansomwareCampaignUse": "known"}
    assert kev_fact(other).ransomware is False


def test_unreadable_entry_is_counted_not_fatal():
    result = fetch()
    assert result.status == "ok"
    assert result.skipped_items == 1
    assert len(result.kev_catalog) == READABLE_ENTRIES


def test_an_entry_missing_a_text_field_is_skipped_but_stays_in_the_catalog():
    body = {"vulnerabilities": [{"cveID": "CVE-2026-7777", "dateAdded": "2026-12-05"}]}
    response = HttpResult(200, {}, json.dumps(body).encode(), KEV_URL)
    result = adapter.fetch(FakeSource(), FakeHttp(response))
    assert (result.items, result.skipped_items) == ([], 1)
    assert [fact.cve_id for fact in result.kev_catalog] == ["CVE-2026-7777"]


def test_not_modified_keeps_facts():
    http = FakeHttp(HttpResult(304, {}, b"", KEV_URL))
    result = adapter.fetch(FakeSource(etag='"abc"'), http)
    assert result.status == "not_modified"
    assert result.kev_catalog is None
    assert result.items == []


def test_not_a_catalog_is_an_error():
    result = fetch(name="kev_not_a_catalog.json")
    assert result.status == "error"
    assert result.error == "KEV sent a response that is not a catalog"
    assert result.kev_catalog is None


def test_a_body_that_is_not_json_is_an_error():
    response = HttpResult(200, {}, b"<html>oops</html>", KEV_URL)
    result = adapter.fetch(FakeSource(), FakeHttp(response))
    assert result.error == "KEV sent a response that is not a catalog"


def test_http_errors_report_the_status_and_retry_after():
    response = HttpResult(503, {"retry-after": "120"}, b"", KEV_URL)
    result = adapter.fetch(FakeSource(), FakeHttp(response))
    assert (result.status, result.error, result.retry_after_seconds) == ("error", "HTTP 503", 120)


def test_network_failures_become_error_results():
    http = FakeHttp(error=FetchTimeoutError("www.cisa.gov: timed out"))
    result = adapter.fetch(FakeSource(), http)
    assert (result.status, result.error) == ("error", "www.cisa.gov: timed out")


@pytest.fixture
def kev_source(db, monkeypatch):
    monkeypatch.setattr(adapters, "_registry", {})
    monkeypatch.setattr(adapters, "_entry_points_loaded", True)
    register_adapter(adapter)
    return Source.objects.create(
        kind="cisa_kev", config={}, fetch_key=fetch_key("cisa_kev", {}), next_poll_at=NOW
    )


def poll(source, now=NOW):
    http = FakeHttp(catalog_response())
    return poll_source(source.pk, http=http, now=now, rng=random.Random(0))  # noqa: S311


def article_snapshot():
    return sorted(Article.objects.values_list("dedup_id", "content_hash", "updated_at"))


def test_republished_catalog_changes_nothing(kev_source):
    workspace = User.objects.create_user("alice").personal_workspace
    Subscription.objects.create(
        workspace=workspace, source=kev_source, label="KEV", keep_all_items=True
    )
    poll(kev_source)
    before = (article_snapshot(), InboxItem.objects.count(), VulnerabilityInfo.objects.count())

    second = poll(kev_source, now=NOW + timedelta(hours=1))

    assert second.status == "ok"
    assert (second.new_articles, second.new_inbox_items) == (0, 0)
    after = (article_snapshot(), InboxItem.objects.count(), VulnerabilityInfo.objects.count())
    assert after == before


def test_keep_every_item_subscription_files_new_entries(kev_source):
    workspace = User.objects.create_user("alice").personal_workspace
    Subscription.objects.create(
        workspace=workspace, source=kev_source, label="KEV", keep_all_items=True
    )
    outcome = poll(kev_source)
    assert outcome.new_inbox_items == len(RECENT_IDS)
    filed = Article.objects.filter(inbox_items__workspace=workspace)
    assert sorted(filed.values_list("dedup_id", flat=True)) == RECENT_IDS
    assert VulnerabilityInfo.objects.filter(kev_added_on__isnull=False).count() == READABLE_ENTRIES
