from datetime import date
from decimal import Decimal

import pytest

from rssphaser.articles import vulnerabilities
from rssphaser.articles.models import SEVERITIES, VulnerabilityInfo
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
    KevFact,
    SeverityFact,
    SourceAdapter,
)

pytestmark = pytest.mark.django_db

CVE = "CVE-2026-0001"
GHSA = "GHSA-4fgh-6pqr-7vwx"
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


def test_identifiers_are_normalized_everywhere():
    record_severities([SeverityFact("cve-2026-0001", "nvd", "high", Decimal("8.0"))])
    record_severities([SeverityFact("GHSA-4FGH-6PQR-7VWX", "github", "low")])
    replace_kev_catalog([KevFact("cve-2026-0001", ADDED, False)])

    assert set(VulnerabilityInfo.objects.values_list("identifier", flat=True)) == {CVE, GHSA}
    assert set(facts_for(["Cve-2026-0001", "ghsa-4fgh-6pqr-7vwx"])) == {CVE, GHSA}
    assert VulnerabilityInfo.objects.get(identifier=CVE).in_kev


def test_invalid_identifier_is_skipped():
    assert record_severities([SeverityFact("not-an-id", "nvd", "high")]) == 0
    update = replace_kev_catalog([KevFact("CVE-1", ADDED, False)])
    assert update.added == 0
    assert not VulnerabilityInfo.objects.exists()
    assert facts_for(["not-an-id"]) == {}


def test_severity_is_lower_cased_before_the_check():
    record_severities([SeverityFact(CVE, "nvd", "HIGH", Decimal("8.0"))])
    assert VulnerabilityInfo.objects.get(identifier=CVE).nvd_severity == "high"


def test_unknown_origin_raises():
    with pytest.raises(ValueError):
        record_severities([SeverityFact(CVE, "vendor", "high")])


def test_each_origin_leaves_the_other_columns_alone():
    VulnerabilityInfo.objects.create(identifier=CVE, nvd_severity="high", github_severity="low")
    # Simulate another poll changing the GitHub column after our read.
    stale = facts_for([CVE])[CVE]
    VulnerabilityInfo.objects.filter(identifier=CVE).update(github_severity="critical")
    stale.nvd_severity = "medium"
    vulnerabilities._bulk_update([stale], ["nvd_severity"])

    info = VulnerabilityInfo.objects.get(identifier=CVE)
    assert (info.nvd_severity, info.github_severity) == ("medium", "critical")


def test_a_row_created_between_read_and_create_does_not_raise(monkeypatch):
    VulnerabilityInfo.objects.create(identifier=CVE, github_severity="low")
    real_facts_for = vulnerabilities.facts_for
    reads = []

    def stale_first_read(identifiers):
        reads.append(1)
        return {} if len(reads) == 1 else real_facts_for(identifiers)

    monkeypatch.setattr(vulnerabilities, "facts_for", stale_first_read)

    record_severities([SeverityFact(CVE, "nvd", "high", Decimal("7.5"))])

    info = VulnerabilityInfo.objects.get(identifier=CVE)
    assert (info.nvd_severity, info.github_severity) == ("high", "low")


def test_kev_row_created_between_read_and_create_does_not_raise(monkeypatch):
    VulnerabilityInfo.objects.create(identifier=CVE, nvd_severity="low")
    real_facts_for = vulnerabilities.facts_for
    reads = []

    def stale_first_read(identifiers):
        reads.append(1)
        return {} if len(reads) == 1 else real_facts_for(identifiers)

    monkeypatch.setattr(vulnerabilities, "facts_for", stale_first_read)

    replace_kev_catalog([KevFact(CVE, ADDED, True)])

    info = VulnerabilityInfo.objects.get(identifier=CVE)
    assert info.in_kev
    assert info.nvd_severity == "low"


def test_mixed_origin_batch_counts_each_row_once():
    changed = record_severities(
        [
            SeverityFact(CVE, "nvd", "high", Decimal("8.0")),
            SeverityFact(CVE, "github", "low"),
            SeverityFact(GHSA, "github", "medium"),
        ]
    )

    assert changed == 2
    info = VulnerabilityInfo.objects.get(identifier=CVE)
    assert (info.nvd_severity, info.github_severity) == ("high", "low")


def test_duplicate_ids_in_one_batch_keep_the_last():
    record_severities(
        [
            SeverityFact(CVE, "nvd", "low", Decimal("2.0")),
            SeverityFact("cve-2026-0001", "nvd", "high", Decimal("8.0")),
        ]
    )
    assert VulnerabilityInfo.objects.get(identifier=CVE).nvd_severity == "high"


def test_nvd_score_change_updates_an_existing_row():
    record_severities([SeverityFact(CVE, "nvd", "high", Decimal("7.5"))])
    assert record_severities([SeverityFact(CVE, "nvd", "high", Decimal("8.8"))]) == 1
    assert VulnerabilityInfo.objects.get(identifier=CVE).nvd_score == Decimal("8.8")


def _store_kev(count):
    entries = [KevFact(f"CVE-2026-{number:04d}", ADDED, False) for number in range(count)]
    replace_kev_catalog(entries)


def test_guard_boundary_clears_25_and_holds_26():
    _store_kev(MAX_KEV_REMOVALS_PER_POLL)
    update = replace_kev_catalog([])
    assert (update.removed, update.held_removals) == (MAX_KEV_REMOVALS_PER_POLL, 0)

    _store_kev(MAX_KEV_REMOVALS_PER_POLL + 1)
    update = replace_kev_catalog([])
    assert (update.removed, update.held_removals) == (0, MAX_KEV_REMOVALS_PER_POLL + 1)


def test_held_shrink_still_applies_additions():
    _store_kev(30)
    update = replace_kev_catalog([KevFact("CVE-2027-0001", ADDED, True)])

    assert (update.added, update.removed, update.held_removals) == (1, 0, 30)
    assert VulnerabilityInfo.objects.get(identifier="CVE-2027-0001").in_kev


def test_first_load_counts_every_entry_as_added():
    entries = [KevFact(f"CVE-2026-{number:04d}", ADDED, False) for number in range(3)]
    assert replace_kev_catalog(entries).added == 3
    assert replace_kev_catalog(entries).added == 0


def test_a_fact_with_a_non_text_severity_or_identifier_is_skipped():
    facts = [
        SeverityFact(CVE, "nvd", None),
        SeverityFact(123, "nvd", "high"),
        SeverityFact(None, "github", "high"),
    ]
    assert record_severities(facts) == 0
    assert not VulnerabilityInfo.objects.exists()


@pytest.mark.parametrize("score", [Decimal("100"), Decimal("-1"), Decimal("NaN"), Decimal("Inf")])
def test_an_out_of_range_score_is_dropped_but_the_severity_kept(score):
    assert record_severities([SeverityFact(CVE, "nvd", "high", score)]) == 1
    info = VulnerabilityInfo.objects.get(identifier=CVE)
    assert info.nvd_severity == "high"
    assert info.nvd_score is None


def test_a_score_at_the_ends_of_the_range_is_kept():
    record_severities([SeverityFact(CVE, "nvd", "low", Decimal("0"))])
    assert VulnerabilityInfo.objects.get(identifier=CVE).nvd_score == Decimal("0")
    record_severities([SeverityFact(CVE, "nvd", "critical", Decimal("10"))])
    assert VulnerabilityInfo.objects.get(identifier=CVE).nvd_score == Decimal("10")
