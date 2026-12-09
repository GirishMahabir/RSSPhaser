from datetime import date
from decimal import Decimal

import pytest

from rssphaser.articles.models import VulnerabilityInfo
from rssphaser.articles.vulnerabilities import (
    MAX_KEV_REMOVALS_PER_POLL,
    facts_for,
    record_severities,
    replace_kev_catalog,
)
from rssphaser.core.models import InstanceSettings
from rssphaser.sources import adapters
from rssphaser.sources.adapters import enabled_adapters, register_adapter
from rssphaser.sources.adapters.base import (
    SEVERITIES,
    KevFact,
    SeverityFact,
    SourceAdapter,
)

pytestmark = pytest.mark.django_db

CVE = "CVE-2026-0001"
GHSA = "GHSA-abcd-efgh-jkmn"
ADDED = date(2026, 12, 1)


class StubAdapter(SourceAdapter):
    label = "stub"
    minimum_interval_minutes = 60

    def __init__(self, kind):
        self.kind = kind

    def config_form_class(self):
        raise NotImplementedError

    def canonical_config(self, raw):
        raise NotImplementedError

    def display_url(self, config):
        raise NotImplementedError

    def fetch(self, source, http):
        raise NotImplementedError


def test_severities_are_ordered_lowest_first():
    assert SEVERITIES == ("low", "medium", "high", "critical")


def test_switches_default_off_and_hide_the_kinds(monkeypatch):
    monkeypatch.setattr(adapters, "_registry", {})
    monkeypatch.setattr(adapters, "_entry_points_loaded", True)
    for kind in ("rss", "cisa_kev", "nvd"):
        register_adapter(StubAdapter(kind))

    assert set(enabled_adapters()) == {"rss"}

    InstanceSettings.objects.update_or_create(
        pk=1, defaults={"adapter_cisa_kev_enabled": True, "adapter_nvd_enabled": True}
    )
    assert set(enabled_adapters()) == {"rss", "cisa_kev", "nvd"}


def test_record_severities_writes_only_the_origin_columns():
    record_severities([SeverityFact(CVE, "nvd", "high", Decimal("8.1"))])
    record_severities([SeverityFact(CVE, "github", "low")])

    info = VulnerabilityInfo.objects.get(identifier=CVE)
    assert (info.nvd_severity, info.nvd_score) == ("high", Decimal("8.1"))
    assert info.github_severity == "low"


def test_record_severities_returns_changed_rows_only():
    fact = SeverityFact(CVE, "nvd", "high", Decimal("8.1"))
    assert record_severities([fact]) == 1
    assert record_severities([fact]) == 0


def test_severity_prefers_nvd_over_github():
    record_severities([SeverityFact(GHSA, "github", "medium")])
    info = VulnerabilityInfo.objects.get(identifier=GHSA)
    assert info.severity == "medium"

    record_severities([SeverityFact(GHSA, "nvd", "critical", Decimal("9.8"))])
    info.refresh_from_db()
    assert info.severity == "critical"


def test_unknown_severity_ignored():
    assert record_severities([SeverityFact(CVE, "github", "unknown")]) == 0
    assert not VulnerabilityInfo.objects.exists()


def test_replace_kev_catalog_adds_and_removes():
    replace_kev_catalog([KevFact(CVE, ADDED, True), KevFact("CVE-2026-0002", ADDED, False)])
    first = VulnerabilityInfo.objects.get(identifier=CVE)
    assert first.in_kev
    assert first.kev_ransomware

    update = replace_kev_catalog([KevFact("CVE-2026-0002", ADDED, False)])

    assert (update.added, update.removed, update.held_removals) == (0, 1, 0)
    first.refresh_from_db()
    assert not first.in_kev
    assert not first.kev_ransomware
    assert VulnerabilityInfo.objects.get(identifier="CVE-2026-0002").in_kev


def test_kev_removal_keeps_the_severity_columns():
    record_severities([SeverityFact(CVE, "nvd", "high", Decimal("7.5"))])
    replace_kev_catalog([KevFact(CVE, ADDED, False)])
    replace_kev_catalog([KevFact("CVE-2026-0002", ADDED, False)])

    assert VulnerabilityInfo.objects.get(identifier=CVE).nvd_severity == "high"


def test_large_kev_shrink_holds_removals():
    entries = [KevFact(f"CVE-2026-{number:04d}", ADDED, False) for number in range(30)]
    replace_kev_catalog(entries)

    update = replace_kev_catalog([])

    assert 30 > MAX_KEV_REMOVALS_PER_POLL
    assert (update.removed, update.held_removals) == (0, 30)
    assert VulnerabilityInfo.objects.filter(kev_added_on__isnull=False).count() == 30


def test_facts_for_reads_in_batches(django_assert_max_num_queries):
    identifiers = [f"CVE-2026-{number:05d}" for number in range(1200)]
    VulnerabilityInfo.objects.create(identifier=identifiers[1000], nvd_severity="low")

    with django_assert_max_num_queries(3):
        found = facts_for(identifiers)

    assert list(found) == [identifiers[1000]]
