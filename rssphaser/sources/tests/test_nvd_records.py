import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from rssphaser.sources.adapters.base import SeverityFact
from rssphaser.sources.adapters.common import (
    MAX_TEXT_LENGTH,
    NVD_DETAIL_URL,
    UNREADABLE_RECORD_ERRORS,
)
from rssphaser.sources.adapters.nvd_records import (
    MAX_PRODUCTS,
    TITLE_DESCRIPTION_LENGTH,
    CvssRating,
    affected_products,
    cvss_rating,
    english_description,
    normalize_cve,
    severity_fact,
)

FIXTURES = Path(__file__).parent / "fixtures"


def load_cves(name: str) -> list[dict]:
    body = json.loads((FIXTURES / name).read_text())
    return [entry["cve"] for entry in body["vulnerabilities"]]


def page_cve(cve_id: str) -> dict:
    return next(cve for cve in load_cves("nvd_page1.json") if cve["id"] == cve_id)


def match(criteria: str, **extra) -> dict:
    return {"criteria": f"cpe:2.3:a:{criteria}:1.0:*:*:*:*:*:*:*", **extra}


def configuration(*matches: dict) -> list:
    return [{"nodes": [{"cpeMatch": list(matches)}]}]


def test_rating_prefers_v31_primary():
    rating = cvss_rating(page_cve("CVE-2026-2001")["metrics"])
    assert rating == CvssRating("3.1", Decimal("7.5"), "high")


def test_rating_falls_back_to_v40_then_v2():
    v40 = cvss_rating(page_cve("CVE-2026-2002")["metrics"])
    v2 = cvss_rating(page_cve("CVE-2026-2003")["metrics"])
    assert v40 == CvssRating("4.0", Decimal("9.3"), "critical")
    assert v2 == CvssRating("2.0", Decimal("4.3"), "medium")


def test_rating_takes_the_first_entry_when_none_is_primary():
    secondary = {"type": "Secondary", "cvssData": {"baseScore": 6.1, "baseSeverity": "MEDIUM"}}
    assert cvss_rating({"cvssMetricV31": [secondary]}).score == Decimal("6.1")


def test_rating_none_without_metrics_or_with_severity_none():
    none_severity = {"type": "Primary", "cvssData": {"baseScore": 0.0, "baseSeverity": "NONE"}}
    assert cvss_rating({}) is None
    assert cvss_rating({"cvssMetricV31": []}) is None
    assert cvss_rating({"cvssMetricV31": [none_severity]}) is None


def test_product_list_is_deduplicated_and_capped():
    cve = load_cves("nvd_many_products.json")[0]
    products = affected_products(cve["configurations"])
    assert len(products.names) == MAX_PRODUCTS
    assert products.names == sorted(products.names)
    assert len(set(products.names)) == MAX_PRODUCTS
    assert products.more == 40 - MAX_PRODUCTS


def test_product_names_replace_underscores_with_spaces():
    products = affected_products(page_cve("CVE-2026-2001")["configurations"])
    assert products.names == ["acme parser", "acme web server"]
    assert products.more == 0


def test_non_vulnerable_matches_left_out():
    configurations = configuration(
        match("a:one", vulnerable=True),
        match("a:two", vulnerable=False),
        match("a:three"),
    )
    assert affected_products(configurations).names == ["a one", "a three"]


def test_english_description_chosen():
    descriptions = [{"lang": "es", "value": "Hola"}, {"lang": "en", "value": "Hello"}]
    assert english_description(descriptions) == "Hello"
    assert english_description(descriptions[:1]) == "Hola"
    assert english_description([]) == ""


def test_item_mapping_puts_products_and_severity_in_text():
    item = normalize_cve(page_cve("CVE-2026-2001"))
    assert item.dedup_id == "CVE-2026-2001"
    assert item.title.startswith("CVE-2026-2001: Buffer overflow")
    assert item.link == NVD_DETAIL_URL + "CVE-2026-2001"
    assert item.identifiers == ("CVE-2026-2001",)
    assert item.published == datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    assert item.text.splitlines() == [
        "Buffer overflow in the parser allows remote code execution.",
        "Severity: high (CVSS 3.1 score 7.5)",
        "Affected: acme parser, acme web server",
    ]
    assert "<p>Severity: high (CVSS 3.1 score 7.5)</p>" in item.html
    assert item.extra == {
        "severity": "high",
        "cvss_score": "7.5",
        "cvss_version": "3.1",
        "last_modified": "2026-12-02T11:30:00.000",
        "withdrawn": False,
    }


def test_unrated_item_has_no_severity_line():
    item = normalize_cve({**page_cve("CVE-2026-2001"), "metrics": {}})
    assert "Severity:" not in item.text
    assert item.extra["severity"] == ""
    assert item.extra["cvss_score"] == ""


def test_long_product_list_ends_with_and_n_more_on_the_same_line():
    item = normalize_cve(load_cves("nvd_many_products.json")[0])
    affected = [line for line in item.text.splitlines() if line.startswith("Affected:")]
    assert len(affected) == 1
    assert affected[0].endswith(", … and 15 more")
    assert affected[0].count(",") == MAX_PRODUCTS


def test_item_text_stays_within_the_text_limit():
    huge = {"lang": "en", "value": "word " * MAX_TEXT_LENGTH}
    item = normalize_cve({**load_cves("nvd_many_products.json")[0], "descriptions": [huge]})
    assert len(item.text) <= MAX_TEXT_LENGTH
    assert "Affected: " in item.text
    assert item.text.endswith(", … and 15 more")
    assert "and 15 more" in item.html


def test_rejected_cve_marked_withdrawn():
    item = normalize_cve(load_cves("nvd_rejected.json")[0])
    assert item.extra["withdrawn"] is True
    assert normalize_cve(page_cve("CVE-2026-2001")).extra["withdrawn"] is False


def test_published_without_offset_is_utc():
    cve = page_cve("CVE-2026-2001")
    assert normalize_cve(cve).published.tzinfo == UTC
    with_offset = {**cve, "published": "2026-12-01T10:00:00.000+02:00"}
    assert normalize_cve(with_offset).published == datetime(2026, 12, 1, 8, 0, tzinfo=UTC)


def test_title_is_cut_on_a_word():
    long_description = {"lang": "en", "value": "alpha " * 100}
    item = normalize_cve({**page_cve("CVE-2026-2001"), "descriptions": [long_description]})
    summary = item.title.removeprefix("CVE-2026-2001: ")
    assert summary.endswith("alpha…")
    assert len(summary) <= TITLE_DESCRIPTION_LENGTH + 1


def test_short_description_is_not_cut():
    item = normalize_cve(page_cve("CVE-2026-2002"))
    assert item.title == "CVE-2026-2002: A flaw."


def test_severity_fact_from_the_rating():
    fact = severity_fact(page_cve("CVE-2026-2001"))
    assert fact == SeverityFact("CVE-2026-2001", "nvd", "high", Decimal("7.5"))


def test_severity_fact_none_when_unrated():
    assert severity_fact({**page_cve("CVE-2026-2001"), "metrics": {}}) is None


def test_title_of_exactly_the_limit_is_not_cut():
    exact = {"lang": "en", "value": "a" * TITLE_DESCRIPTION_LENGTH}
    item = normalize_cve({**page_cve("CVE-2026-2001"), "descriptions": [exact]})
    assert item.title == "CVE-2026-2001: " + "a" * TITLE_DESCRIPTION_LENGTH


def test_title_cuts_a_single_long_word_at_the_limit():
    word = {"lang": "en", "value": "a" * 500}
    item = normalize_cve({**page_cve("CVE-2026-2001"), "descriptions": [word]})
    assert item.title == "CVE-2026-2001: " + "a" * TITLE_DESCRIPTION_LENGTH + "…"


def test_title_collapses_newlines_and_runs_of_spaces():
    text = {"lang": "en", "value": "first line\n\nsecond   line"}
    item = normalize_cve({**page_cve("CVE-2026-2001"), "descriptions": [text]})
    assert item.title == "CVE-2026-2001: first line second line"


def broken(**changes) -> dict:
    return {**page_cve("CVE-2026-2001"), **changes}


MALFORMED_RECORDS = {
    "missing id": {key: value for key, value in broken().items() if key != "id"},
    "none published": broken(published=None),
    "unparsable published": broken(published="yesterday"),
    "non-numeric score": broken(
        metrics={"cvssMetricV31": [{"cvssData": {"baseScore": "high", "baseSeverity": "HIGH"}}]}
    ),
    "short cpe": broken(configurations=configuration({"criteria": "cpe:2.3:a"})),
    "metric entry not a dict": broken(metrics={"cvssMetricV31": ["oops"]}),
    "none descriptions": broken(descriptions=None),
}


@pytest.mark.parametrize("record", MALFORMED_RECORDS.values(), ids=MALFORMED_RECORDS.keys())
def test_malformed_record_raises_only_unreadable_errors(record):
    with pytest.raises(UNREADABLE_RECORD_ERRORS):
        normalize_cve(record)


SEVERITY_FACT_SHAPES = ["missing id", "non-numeric score", "metric entry not a dict"]


@pytest.mark.parametrize("shape", SEVERITY_FACT_SHAPES)
def test_severity_fact_of_a_malformed_record_raises_only_unreadable_errors(shape):
    with pytest.raises(UNREADABLE_RECORD_ERRORS):
        severity_fact(MALFORMED_RECORDS[shape])
