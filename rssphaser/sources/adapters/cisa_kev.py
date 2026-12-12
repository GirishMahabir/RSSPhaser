"""The CISA Known Exploited Vulnerabilities (KEV) catalog source type."""

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta

from django import forms

from rssphaser.sources.adapters.base import FetchResult, KevFact, NormalizedItem, SourceAdapter
from rssphaser.sources.adapters.common import (
    ERROR_STATUS_START,
    FIRST_POLL_LOOKBACK,
    NVD_DETAIL_URL,
    UNREADABLE_RECORD_ERRORS,
    paragraphs_html,
    parse_json_body,
    retry_after_seconds,
)
from rssphaser.sources.content import extract_identifiers, safe_link
from rssphaser.sources.errors import FetchError
from rssphaser.sources.http import SafeHttpClient

KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
ITEM_WINDOW = timedelta(days=30)
AUTHOR = "CISA KEV catalog"
NOT_MODIFIED = 304
NOT_A_CATALOG = "KEV sent a response that is not a catalog"


class CisaKevConfigForm(forms.Form):
    """There is one catalog, so adding the source asks for nothing."""


class CisaKevAdapter(SourceAdapter):
    """Reads the KEV catalog: new entries become items, the whole catalog becomes facts."""

    kind = "cisa_kev"
    label = "CISA Known Exploited Vulnerabilities"
    minimum_interval_minutes = 60
    sample_config = {}
    polled_without_subscription = True

    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self._clock = clock

    def config_form_class(self) -> type[forms.Form]:
        return CisaKevConfigForm

    def canonical_config(self, raw: dict) -> dict:
        return {}

    def display_url(self, config: dict) -> str:
        return KEV_URL

    def fetch(self, source, http: SafeHttpClient) -> FetchResult:
        try:
            result = http.get(
                KEV_URL, etag=source.etag or None, last_modified=source.last_modified or None
            )
        except FetchError as error:
            return FetchResult("error", error=str(error))
        if result.status == NOT_MODIFIED:
            return FetchResult("not_modified")
        if result.status >= ERROR_STATUS_START:
            return FetchResult(
                "error",
                error=f"HTTP {result.status}",
                retry_after_seconds=retry_after_seconds(result),
            )
        entries = _catalog_entries(parse_json_body(result))
        if entries is None:
            return FetchResult("error", error=NOT_A_CATALOG)
        return self._result_for(source, result, entries)

    def _result_for(self, source, result, entries: list) -> FetchResult:
        since = _items_since(source.cursor, self._clock().date())
        readable, unreadable = _readable_entries(entries)
        items, skipped = _new_items(readable, since)
        state = {
            "since": since.isoformat(),
            "etag": result.headers.get("etag", ""),
            "last_modified": result.headers.get("last-modified", ""),
        }
        return FetchResult(
            "ok",
            items=items,
            state=state,
            skipped_items=unreadable + skipped,
            kev_catalog=[fact for _entry, fact in readable],
        )


def _catalog_entries(body) -> list | None:
    """The catalog's entries, or None when the body is not a catalog."""
    if not isinstance(body, dict):
        return None
    entries = body.get("vulnerabilities")
    if not isinstance(entries, list):
        return None
    return entries


def _items_since(cursor: dict, today: date) -> date:
    """Items are entries added on or after this day: the stored cursor, or a week ago on the first
    poll; never older than the item window, so a long-running source does not re-send years.

    The poll stores this same day back, so ``since`` only moves when the window start passes it
    and entries are re-sent on every poll until then. That is deliberate and harmless: a re-sent
    entry is an unchanged article, which the pipeline ignores."""
    try:
        since = date.fromisoformat(cursor["since"])
    except UNREADABLE_RECORD_ERRORS:
        since = today - FIRST_POLL_LOOKBACK
    return max(since, today - ITEM_WINDOW)


def _readable_entries(entries: list) -> tuple[list[tuple[dict, KevFact]], int]:
    """(entry, fact) for each readable entry, and how many entries were unreadable."""
    readable = []
    unreadable = 0
    for entry in entries:
        try:
            readable.append((entry, kev_fact(entry)))
        except UNREADABLE_RECORD_ERRORS:
            unreadable += 1
    return readable, unreadable


def _new_items(readable: list[tuple[dict, KevFact]], since: date) -> tuple[list, int]:
    """The entries added since ``since`` as items, and how many of them could not be read.
    Older entries are not normalized: only their fact is kept."""
    items = []
    skipped = 0
    for entry, fact in readable:
        if fact.added_on < since:
            continue
        try:
            items.append(normalize_entry(entry))
        except UNREADABLE_RECORD_ERRORS:
            skipped += 1
    return items, skipped


def kev_fact(entry: dict) -> KevFact:
    """The catalog fact for one entry. Raises when the id or the date is missing or malformed."""
    return KevFact(
        cve_id=_required(entry, "cveID"),
        added_on=date.fromisoformat(entry["dateAdded"]),
        ransomware=_is_ransomware(entry),
    )


def _is_ransomware(entry: dict) -> bool:
    return entry.get("knownRansomwareCampaignUse") == "Known"


def normalize_entry(entry: dict) -> NormalizedItem:
    """Turn one catalog entry into the item every adapter produces."""
    cve_id = _required(entry, "cveID")
    added_on = date.fromisoformat(entry["dateAdded"])
    paragraphs = _paragraphs(entry, cve_id, added_on)
    return NormalizedItem(
        dedup_id=cve_id,
        title=f"{cve_id}: {_required(entry, 'vulnerabilityName')}",
        link=safe_link(NVD_DETAIL_URL + cve_id),
        html=paragraphs_html(paragraphs),
        text="\n".join(paragraphs),
        author=AUTHOR,
        published=datetime.combine(added_on, time.min, tzinfo=UTC),
        identifiers=extract_identifiers(cve_id),
        extra=_extra(entry, added_on),
    )


def _required(entry: dict, name: str) -> str:
    """A text field the entry must have: missing, empty or not text raises."""
    value = entry[name]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} is empty")
    return value.strip()


def _paragraphs(entry: dict, cve_id: str, added_on: date) -> list[str]:
    """One paragraph per line of the item text; empty ones are left out."""
    affected = f"{entry.get('vendorProject', '')} {entry.get('product', '')}".strip()
    parts = [
        entry.get("shortDescription", ""),
        f"Actively exploited: in the CISA KEV catalog since {added_on.isoformat()}",
        f"Affected: {affected}" if affected else "",
        _labelled("Required action", entry.get("requiredAction", "")),
        _labelled("Due date", entry.get("dueDate", "")),
        "Known ransomware campaign use: yes" if _is_ransomware(entry) else "",
        entry.get("notes", ""),
    ]
    return [part for part in parts if part]


def _labelled(label: str, value: str) -> str:
    return f"{label}: {value}" if value else ""


def _extra(entry: dict, added_on: date) -> dict:
    return {
        "kev_added_on": added_on.isoformat(),
        "kev_due_on": entry.get("dueDate", ""),
        "ransomware": _is_ransomware(entry),
        "vendor": entry.get("vendorProject", ""),
        "product": entry.get("product", ""),
    }
