import datetime
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from rssphaser.core.models import InstanceSettings
from rssphaser.sources.adapters.base import FetchResult, KevFact, NormalizedItem, SeverityFact
from rssphaser.sources.http import HttpResult
from rssphaser.sources.management.commands import check_adapters

RSS_BODY = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>
<item><title>First post</title><link>https://example.org/1</link></item></channel></rss>"""

pytestmark = pytest.mark.django_db


class FakeSafeHttpClient:
    """Replaces SafeHttpClient in the command; every URL answers with the same feed."""

    status = 200

    def get(self, url, **kwargs):
        return HttpResult(self.status, {}, RSS_BODY, url)


def run_check(*arguments):
    out, err = StringIO(), StringIO()
    try:
        call_command("check_adapters", *arguments, stdout=out, stderr=err)
    finally:
        run_check.output = out.getvalue() + err.getvalue()


def test_config_check_validates_the_sample_of_each_enabled_adapter():
    run_check()
    assert "rss: sample configuration is valid" in run_check.output
    assert "github_advisories" not in run_check.output  # the instance switch is off


def test_config_check_includes_an_adapter_switched_on_for_the_instance():
    InstanceSettings.objects.update_or_create(
        pk=1, defaults={"adapter_github_advisories_enabled": True}
    )
    run_check()
    assert "github_advisories: sample configuration is valid" in run_check.output


def test_the_live_environment_switch_enables_the_adapter(monkeypatch):
    monkeypatch.setenv("ADAPTER_GITHUB_ADVISORIES_LIVE", "1")
    run_check()
    assert "github_advisories: sample configuration is valid" in run_check.output


def test_live_check_reports_item_count_and_first_title(monkeypatch):
    monkeypatch.setattr(check_adapters, "SafeHttpClient", FakeSafeHttpClient)
    run_check("--live")
    assert "rss: 1 items, 0 KEV entries, 0 severities, first: First post" in run_check.output


def test_live_check_fails_with_exit_status_one_on_an_error(monkeypatch):
    monkeypatch.setattr(FakeSafeHttpClient, "status", 500)
    monkeypatch.setattr(check_adapters, "SafeHttpClient", FakeSafeHttpClient)
    with pytest.raises(CommandError) as raised:
        run_check("--live")
    assert raised.value.returncode == 1
    assert "rss: FAILED - HTTP 500" in run_check.output


class StubAdapter:
    """An adapter whose fetch returns a prepared result."""

    kind = "stub"
    sample_config = {}

    def __init__(self, result):
        self.result = result

    def canonical_config(self, raw):
        return raw

    def fetch(self, source, http):
        return self.result


def an_item():
    return NormalizedItem("id", "A title", "https://example.org/a", "", "")


def a_kev_fact():
    return KevFact("CVE-2024-0001", datetime.date(2024, 1, 1), False)


def check_stub(**result_fields):
    result = FetchResult("ok", **result_fields)
    return check_adapters.check_live(StubAdapter(result))


def test_live_check_fails_on_skipped_records():
    with pytest.raises(check_adapters.AdapterCheckError, match="1 record"):
        check_stub(items=[an_item()], skipped_items=1)


def test_live_check_fails_on_empty_kev_catalog():
    with pytest.raises(check_adapters.AdapterCheckError, match="no KEV"):
        check_stub(items=[], kev_catalog=[])


def test_live_check_warns_but_passes_on_a_kev_catalog_without_new_items():
    message = check_stub(items=[], kev_catalog=[a_kev_fact()])
    assert message.startswith("0 items, 1 KEV entries")
    assert "warning" in message


def test_live_check_fails_when_nvd_returns_no_items():
    adapter = StubAdapter(FetchResult("ok", items=[]))
    adapter.kind = "nvd"
    with pytest.raises(check_adapters.AdapterCheckError, match="no items"):
        check_adapters.check_live(adapter)


def test_live_check_counts_severities():
    facts = [SeverityFact("CVE-2024-0002", "nvd", "high")]
    message = check_stub(items=[an_item()], severity_facts=facts)
    assert message == "1 items, 0 KEV entries, 1 severities, first: A title"
