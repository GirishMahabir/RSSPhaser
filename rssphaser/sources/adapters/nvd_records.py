"""Pure functions that turn NVD CVE records into items and severity facts. No HTTP here.

For a malformed record, ``normalize_cve`` and ``severity_fact`` raise only
``UNREADABLE_RECORD_ERRORS``: the caller counts the record as skipped.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from rssphaser.articles.models import SEVERITIES
from rssphaser.sources.adapters.base import NormalizedItem, SeverityFact
from rssphaser.sources.adapters.common import MAX_TEXT_LENGTH, NVD_DETAIL_URL, paragraphs_html
from rssphaser.sources.content import extract_identifiers, safe_link

MAX_PRODUCTS = 25
TITLE_DESCRIPTION_LENGTH = 160
# Version 3 first, because GitHub and most readers quote it.
METRIC_PREFERENCE = ("cvssMetricV31", "cvssMetricV30", "cvssMetricV40", "cvssMetricV2")
METRIC_VERSIONS = {
    "cvssMetricV31": "3.1",
    "cvssMetricV30": "3.0",
    "cvssMetricV40": "4.0",
    "cvssMetricV2": "2.0",
}
PRIMARY = "Primary"
REJECTED_STATUS = "Rejected"  # unconfirmed until the live check (Task 11)
AUTHOR = "National Vulnerability Database"
# descriptions[].lang == "en" and descriptions[].value: unconfirmed until the live check (Task 11)
ENGLISH = "en"
# The description is capped so the severity and "Affected:" lines always fit in MAX_TEXT_LENGTH:
# the severity line is under 100 characters, and 25 product names get the rest of the room.
DESCRIPTION_LIMIT = MAX_TEXT_LENGTH - 10_000
CPE_VENDOR_FIELD = 3
CPE_PRODUCT_FIELD = 4


@dataclass(frozen=True)
class CvssRating:
    version: str
    score: Decimal
    severity: str  # one of SEVERITIES


@dataclass(frozen=True)
class AffectedProducts:
    """Up to MAX_PRODUCTS "vendor product" names, and how many more were left out."""

    names: list[str]
    more: int


def cvss_rating(metrics: dict) -> CvssRating | None:
    """The preferred CVSS rating, or None when there is none or its severity is not rated."""
    for metric_key in METRIC_PREFERENCE:
        entries = metrics.get(metric_key)
        if entries:
            return _rating_from(metric_key, _primary_entry(entries))
    return None


def _primary_entry(entries: list) -> dict:
    for entry in entries:
        if entry.get("type") == PRIMARY:
            return entry
    return entries[0]


def _rating_from(metric_key: str, entry: dict) -> CvssRating | None:
    cvss_data = entry["cvssData"]
    # Version 2 keeps baseSeverity on the metric itself, the others inside cvssData.
    severity = str(entry.get("baseSeverity") or cvss_data.get("baseSeverity", "")).lower()
    if severity not in SEVERITIES:
        return None
    return CvssRating(
        version=METRIC_VERSIONS[metric_key],
        score=Decimal(str(cvss_data["baseScore"])),
        severity=severity,
    )


def affected_products(configurations: list) -> AffectedProducts:
    """The distinct, sorted "vendor product" names, capped at MAX_PRODUCTS."""
    names = sorted(_product_names(configurations))
    return AffectedProducts(names=names[:MAX_PRODUCTS], more=max(len(names) - MAX_PRODUCTS, 0))


def _product_names(configurations: list) -> set[str]:
    names = set()
    for configuration in configurations:
        for node in configuration.get("nodes", []):
            names.update(_node_products(node))
    return names


def _node_products(node: dict) -> set[str]:
    names = set()
    for cpe_match in node.get("cpeMatch", []):
        # A missing key counts as vulnerable: unconfirmed until the live check (Task 11).
        if not cpe_match.get("vulnerable", True):
            continue
        names.add(_product_name(cpe_match["criteria"]))  # unconfirmed until Task 11
    return names


def _product_name(criteria: str) -> str:
    """ "vendor product" from a CPE 2.3 name; underscores in a field are shown as spaces."""
    fields = criteria.split(":")
    vendor, product = fields[CPE_VENDOR_FIELD], fields[CPE_PRODUCT_FIELD]
    return f"{vendor} {product}".replace("_", " ")


def english_description(descriptions: list) -> str:
    """The English description, else the first one, else an empty string."""
    for description in descriptions:
        if description.get("lang") == ENGLISH:
            return description["value"]
    if descriptions:
        return descriptions[0]["value"]
    return ""


def normalize_cve(record: dict) -> NormalizedItem:
    """Turn one ``vulnerabilities[i]["cve"]`` record into the item every adapter produces."""
    cve_id = record["id"]
    description = english_description(record.get("descriptions", []))[:DESCRIPTION_LIMIT]
    rating = cvss_rating(record.get("metrics", {}))
    paragraphs = _paragraphs(description, rating, record.get("configurations", []))
    return NormalizedItem(
        dedup_id=cve_id,
        title=_title(cve_id, description),
        link=safe_link(NVD_DETAIL_URL + cve_id),
        html=paragraphs_html(paragraphs),
        text="\n".join(paragraphs),
        author=AUTHOR,
        published=_utc(record["published"]),
        identifiers=extract_identifiers(cve_id),
        extra=_extra(record, rating),
    )


def _title(cve_id: str, description: str) -> str:
    summary = _cut_on_a_word(" ".join(description.split()), TITLE_DESCRIPTION_LENGTH)
    return f"{cve_id}: {summary}" if summary else cve_id


def _cut_on_a_word(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    head = text[:limit]
    if " " in head:
        head = head.rsplit(" ", 1)[0]
    return head + "…"


def _utc(value: str) -> datetime:
    """A timestamp with no offset is read as UTC (unconfirmed until the live check, Task 11)."""
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


def _paragraphs(description: str, rating: CvssRating | None, configurations: list) -> list[str]:
    """One paragraph per line of the item text; empty ones are left out."""
    parts = [description, _severity_line(rating), _affected_line(affected_products(configurations))]
    return [part for part in parts if part]


def _severity_line(rating: CvssRating | None) -> str:
    if rating is None:
        return ""
    return f"Severity: {rating.severity} (CVSS {rating.version} score {rating.score})"


def _affected_line(products: AffectedProducts) -> str:
    if not products.names:
        return ""
    line = "Affected: " + ", ".join(products.names)
    if products.more:
        line += f", … and {products.more} more"
    return line


def _extra(record: dict, rating: CvssRating | None) -> dict:
    return {
        "severity": rating.severity if rating else "",
        "cvss_score": str(rating.score) if rating else "",
        "cvss_version": rating.version if rating else "",
        "last_modified": record.get("lastModified", ""),
        "withdrawn": record.get("vulnStatus") == REJECTED_STATUS,
    }


def severity_fact(record: dict) -> SeverityFact | None:
    """The NVD severity for the record's id, or None when it has no usable rating or id."""
    rating = cvss_rating(record.get("metrics", {}))
    identifiers = extract_identifiers(record["id"])
    if rating is None or not identifiers:
        return None
    return SeverityFact(identifiers[0], "nvd", rating.severity, rating.score)
