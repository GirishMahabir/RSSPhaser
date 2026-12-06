from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from rssphaser.core.models import InstanceSettings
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
    assert "rss: 1 item, first: First post" in run_check.output


def test_live_check_fails_with_exit_status_one_on_an_error(monkeypatch):
    monkeypatch.setattr(FakeSafeHttpClient, "status", 500)
    monkeypatch.setattr(check_adapters, "SafeHttpClient", FakeSafeHttpClient)
    with pytest.raises(CommandError) as raised:
        run_check("--live")
    assert raised.value.returncode == 1
    assert "rss: FAILED - HTTP 500" in run_check.output
