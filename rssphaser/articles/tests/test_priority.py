from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test.utils import CaptureQueriesContext

from rssphaser.articles.models import Article, VulnerabilityInfo
from rssphaser.articles.priority import (
    KEV_BONUS,
    REFRESH_BATCH,
    SEVERITY_BONUS,
    Signals,
    bonus_for,
    bonuses_for,
    refresh_bonuses,
    signals_for,
)
from rssphaser.articles.vulnerabilities import record_severities, replace_kev_catalog
from rssphaser.sources.adapters.base import KevFact, SeverityFact
from rssphaser.sources.models import Source

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
CVE = "CVE-2026-0001"
OTHER_CVE = "CVE-2026-0002"
GHSA = "GHSA-4fgh-6pqr-7vwx"


def info(**fields):
    return VulnerabilityInfo(identifier=fields.pop("identifier", CVE), **fields)


@pytest.fixture
def source(db):
    return Source.objects.create(kind="rss", config={"url": "https://example.test/f"})


def make_article(source, number, identifiers, *, fetched_at=NOW, bonus=0):
    return Article.objects.create(
        source=source,
        dedup_id=f"id-{number}",
        title=f"Article {number}",
        identifiers=identifiers,
        fetched_at=fetched_at,
        signal_bonus=bonus,
        content_hash="x",
    )


def bonus_of(article):
    return Article.objects.get(pk=article.pk).signal_bonus


def test_signals_take_kev_from_any_identifier_and_the_highest_severity():
    facts = {
        CVE: info(kev_added_on=date(2026, 11, 20), kev_ransomware=True, nvd_severity="medium"),
        OTHER_CVE: info(
            identifier=OTHER_CVE, kev_added_on=date(2026, 11, 1), github_severity="critical"
        ),
        GHSA: info(identifier=GHSA, github_severity="high"),
    }

    signals = signals_for([CVE, OTHER_CVE, GHSA, "CVE-2026-9999"], facts)

    assert signals == Signals(
        actively_exploited=True,
        ransomware=True,
        kev_added_on=date(2026, 11, 1),
        severity="critical",
    )


def test_signals_are_empty_without_facts():
    assert signals_for([CVE], {}) == Signals()
    assert signals_for([], {CVE: info(nvd_severity="high")}) == Signals()


@pytest.mark.parametrize(
    ("signals", "expected"),
    [
        (Signals(), 0),
        (Signals(severity="low"), 0),
        (Signals(severity="medium"), 1),
        (Signals(severity="high"), 3),
        (Signals(severity="critical"), 5),
        (Signals(actively_exploited=True), KEV_BONUS),
        (Signals(actively_exploited=True, severity="critical"), KEV_BONUS + 5),
        (Signals(actively_exploited=True, severity="low"), KEV_BONUS),
    ],
)
def test_bonus_values(signals, expected):
    assert bonus_for(signals) == expected


def test_bonus_constants_are_the_documented_ones():
    assert KEV_BONUS == 10
    assert SEVERITY_BONUS == {"critical": 5, "high": 3, "medium": 1, "low": 0}


@pytest.mark.django_db
def test_bonuses_for_reads_the_facts_once():
    record_severities([SeverityFact(CVE, "nvd", "high", Decimal("8.0"))])
    replace_kev_catalog([KevFact(OTHER_CVE, date(2026, 12, 1), False)])

    with CaptureQueriesContext(connection) as queries:
        bonuses = bonuses_for({"a": [CVE], "b": [OTHER_CVE], "c": [], "d": [CVE, OTHER_CVE]})

    assert bonuses == {"a": 3, "b": KEV_BONUS, "c": 0, "d": KEV_BONUS + 3}
    assert len(queries) == 1


@pytest.mark.django_db
def test_sweep_updates_only_changed_bonuses(source):
    record_severities([SeverityFact(CVE, "nvd", "critical", Decimal("9.8"))])
    changes = make_article(source, 1, [CVE])
    steady = make_article(source, 2, [CVE], bonus=5)
    no_facts = make_article(source, 3, ["CVE-2026-7777"])

    assert refresh_bonuses(now=NOW) == 1

    assert bonus_of(changes) == 5
    assert bonus_of(steady) == 5
    assert bonus_of(no_facts) == 0
    assert refresh_bonuses(now=NOW) == 0


@pytest.mark.django_db
def test_sweep_lowers_a_bonus_that_no_longer_applies(source):
    stale = make_article(source, 1, [CVE], bonus=KEV_BONUS)

    assert refresh_bonuses(now=NOW) == 1
    assert bonus_of(stale) == 0


@pytest.mark.django_db
def test_sweep_lifts_an_article_after_its_cve_joins_kev(source):
    article = make_article(source, 1, [CVE])
    assert refresh_bonuses(now=NOW) == 0

    replace_kev_catalog([KevFact(CVE, date(2026, 12, 8), True)])

    assert refresh_bonuses(now=NOW) == 1
    assert bonus_of(article) == KEV_BONUS
    assert Article.objects.get(pk=article.pk).updated_at is None


@pytest.mark.django_db
def test_sweep_skips_articles_outside_the_window(source):
    replace_kev_catalog([KevFact(CVE, date(2026, 12, 8), False)])
    old = make_article(source, 1, [CVE], fetched_at=NOW - timedelta(days=91))
    recent = make_article(source, 2, [CVE], fetched_at=NOW - timedelta(days=89))

    assert refresh_bonuses(now=NOW) == 1
    assert bonus_of(old) == 0
    assert bonus_of(recent) == KEV_BONUS


@pytest.mark.django_db
def test_sweep_works_through_every_batch(source, monkeypatch):
    monkeypatch.setattr("rssphaser.articles.priority.REFRESH_BATCH", 2)
    replace_kev_catalog([KevFact(CVE, date(2026, 12, 8), False)])
    articles = [make_article(source, number, [CVE]) for number in range(5)]

    assert refresh_bonuses(now=NOW) == 5
    assert {bonus_of(article) for article in articles} == {KEV_BONUS}


def test_refresh_batch_is_one_thousand():
    assert REFRESH_BATCH == 1000


BEFORE = [("articles", "0004_article_signal_bonus")]
AFTER = [("articles", "0005_backfill_github_severities")]


def migrate_to(targets):
    executor = MigrationExecutor(connection)
    executor.migrate(targets)
    return executor.loader.project_state(targets).apps


@pytest.fixture
def latest_schema_afterwards():
    """Leave the database fully migrated for the tests that follow."""
    yield
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("latest_schema_afterwards")
def test_backfill_copies_stored_github_severities():
    old_apps = migrate_to(BEFORE)
    source_model = old_apps.get_model("sources", "Source")
    article_model = old_apps.get_model("articles", "Article")
    info_model = old_apps.get_model("articles", "VulnerabilityInfo")
    advisories = source_model.objects.create(kind="github_advisories", config={}, fetch_key="a")
    feed = source_model.objects.create(kind="rss", config={}, fetch_key="b")
    fields = {"title": "t", "content_hash": "x", "fetched_at": NOW}
    article_model.objects.create(
        source=advisories,
        dedup_id="1",
        identifiers=[GHSA, CVE],
        extra={"severity": "high"},
        **fields,
    )
    article_model.objects.create(
        source=advisories,
        dedup_id="2",
        identifiers=["GHSA-aaaa-bbbb-cccc"],
        extra={"severity": "x"},
        **fields,
    )
    article_model.objects.create(
        source=feed, dedup_id="3", identifiers=[OTHER_CVE], extra={"severity": "low"}, **fields
    )
    info_model.objects.create(identifier=CVE, nvd_severity="medium")

    new_apps = migrate_to(AFTER)

    infos = new_apps.get_model("articles", "VulnerabilityInfo").objects.all()
    stored = {row.identifier: (row.github_severity, row.nvd_severity) for row in infos}
    assert stored == {GHSA: ("high", ""), CVE: ("high", "medium")}
