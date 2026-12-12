"""The vulnerability facts store: one row per CVE or GHSA id, filled by the feed polls."""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from rssphaser.articles.models import SEVERITIES, VulnerabilityInfo
from rssphaser.sources.adapters.base import KevFact, SeverityFact
from rssphaser.sources.content import normalize_identifier

BATCH_SIZE = 500
# A catalog that suddenly loses more entries than this is more likely a bad download than news.
MAX_KEV_REMOVALS_PER_POLL = 25
ORIGINS = ("nvd", "github")
MAX_SCORE = Decimal(10)


@dataclass(frozen=True)
class KevUpdate:
    added: int  # rows created or changed by the catalog
    removed: int
    held_removals: int


def facts_for(identifiers: Iterable[str]) -> dict[str, VulnerabilityInfo]:
    """The stored facts for ``identifiers``, keyed by normalized id; unknown ids are absent."""
    wanted = _normalized(identifiers)
    found = {}
    for batch in _batches(wanted):
        for info in VulnerabilityInfo.objects.filter(identifier__in=batch):
            found[info.identifier] = info
    return found


def record_severities(facts: list[SeverityFact]) -> int:
    """Store severities, each in its own origin's columns. Returns the number of rows changed."""
    by_origin = _usable_facts_by_origin(facts)
    identifiers = {identifier for origin_facts in by_origin.values() for identifier in origin_facts}
    changed_ids = set()
    with transaction.atomic():
        infos = _existing_or_created(identifiers)
        for origin, origin_facts in by_origin.items():
            changed_ids |= _write_origin(infos, origin, origin_facts)
    return len(changed_ids)


def replace_kev_catalog(entries: list[KevFact]) -> KevUpdate:
    """Make the KEV columns match ``entries``, unless that would drop too many at once."""
    listed = _usable_kev_entries(entries)
    with transaction.atomic():
        infos = _existing_or_created(set(listed))
        changed = _changed_kev_infos(infos, listed)
        _bulk_update(changed, ["kev_added_on", "kev_ransomware"])
        removed, held = _clear_unlisted(set(listed))
    return KevUpdate(added=len(changed), removed=removed, held_removals=held)


def _severity_values(fact: SeverityFact) -> dict:
    """The columns an origin owns, with this fact's values: the one place that maps them."""
    if fact.origin == "nvd":
        return {"nvd_severity": fact.severity, "nvd_score": fact.score}
    if fact.origin == "github":
        return {"github_severity": fact.severity}
    raise ValueError(f"Unknown severity origin: {fact.origin!r}")


def _usable_facts_by_origin(facts: list[SeverityFact]) -> dict[str, dict[str, SeverityFact]]:
    """Valid facts as {origin: {identifier: fact}}; a repeated id keeps its last fact.

    A fact with a bad value is skipped, so one odd record cannot fail the whole poll."""
    by_origin = {}
    for fact in facts:
        if fact.origin not in ORIGINS:
            raise ValueError(f"Unknown severity origin: {fact.origin!r}")
        clean = _clean_fact(fact)
        if clean is not None:
            by_origin.setdefault(clean.origin, {})[clean.identifier] = clean
    return by_origin


def _clean_fact(fact: SeverityFact) -> SeverityFact | None:
    if not isinstance(fact.identifier, str) or not isinstance(fact.severity, str):
        return None
    identifier = normalize_identifier(fact.identifier)
    severity = fact.severity.lower()
    if identifier is None or severity not in SEVERITIES:
        return None
    return SeverityFact(identifier, fact.origin, severity, _valid_score(fact.score))


def _valid_score(score: Decimal | None) -> Decimal | None:
    """The score if it is a number from 0 to 10 (NaN and infinity are not), else None."""
    if not isinstance(score, Decimal) or not score.is_finite():
        return None
    if not 0 <= score <= MAX_SCORE:
        return None
    return score


def _usable_kev_entries(entries: list[KevFact]) -> dict[str, KevFact]:
    listed = {}
    for entry in entries:
        identifier = normalize_identifier(entry.cve_id)
        if identifier is not None:
            listed[identifier] = entry
    return listed


def _existing_or_created(identifiers: set[str]) -> dict[str, VulnerabilityInfo]:
    """Rows for ``identifiers``. Missing ones are created empty; a row another poll created
    first is simply kept (``ignore_conflicts``), and the re-read picks up whichever won."""
    missing = identifiers - set(facts_for(identifiers))
    new_rows = [VulnerabilityInfo(identifier=identifier) for identifier in sorted(missing)]
    VulnerabilityInfo.objects.bulk_create(new_rows, batch_size=BATCH_SIZE, ignore_conflicts=True)
    return facts_for(identifiers)


def _write_origin(
    infos: dict[str, VulnerabilityInfo], origin: str, origin_facts: dict[str, SeverityFact]
) -> set[str]:
    """Update one origin's columns on its rows. Returns the identifiers that changed."""
    changed = []
    columns = set()
    for identifier, fact in origin_facts.items():
        values = _severity_values(fact)
        columns.update(values)
        if _set_changed(infos[identifier], values):
            changed.append(infos[identifier])
    _bulk_update(changed, sorted(columns))
    return {info.identifier for info in changed}


def _changed_kev_infos(
    infos: dict[str, VulnerabilityInfo], listed: dict[str, KevFact]
) -> list[VulnerabilityInfo]:
    changed = []
    for identifier, entry in listed.items():
        values = {"kev_added_on": entry.added_on, "kev_ransomware": entry.ransomware}
        if _set_changed(infos[identifier], values):
            changed.append(infos[identifier])
    return changed


def _set_changed(info: VulnerabilityInfo, new_values: dict) -> bool:
    changed = False
    for column, value in new_values.items():
        if getattr(info, column) != value:
            setattr(info, column, value)
            changed = True
    if changed:
        info.updated_at = timezone.now()  # bulk_update skips auto_now
    return changed


def _bulk_update(infos: list[VulnerabilityInfo], columns: list[str]) -> None:
    """Write only ``columns`` (plus updated_at), so another origin's columns are never touched."""
    VulnerabilityInfo.objects.bulk_update(infos, [*columns, "updated_at"], batch_size=BATCH_SIZE)


def _clear_unlisted(listed_ids: set[str]) -> tuple[int, int]:
    """Clear KEV flags for ids no longer listed. Returns (removed, held back)."""
    in_kev = VulnerabilityInfo.objects.filter(kev_added_on__isnull=False)
    stored_ids = set(in_kev.values_list("identifier", flat=True))
    stale_ids = sorted(stored_ids - listed_ids)
    if len(stale_ids) > MAX_KEV_REMOVALS_PER_POLL:
        return 0, len(stale_ids)
    for batch in _batches(stale_ids):
        VulnerabilityInfo.objects.filter(identifier__in=batch).update(
            kev_added_on=None, kev_ransomware=False, updated_at=timezone.now()
        )
    return len(stale_ids), 0


def _normalized(identifiers: Iterable[str]) -> list[str]:
    normalized = {normalize_identifier(identifier) for identifier in identifiers}
    normalized.discard(None)
    return sorted(normalized)


def _batches(items: list) -> Iterable[list]:
    for start in range(0, len(items), BATCH_SIZE):
        yield items[start : start + BATCH_SIZE]
