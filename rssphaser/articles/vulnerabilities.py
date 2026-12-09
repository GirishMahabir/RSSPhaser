"""The vulnerability facts store: one row per CVE or GHSA id, filled by the feed polls."""

from collections.abc import Iterable
from dataclasses import dataclass

from django.utils import timezone

from rssphaser.articles.models import SEVERITIES, VulnerabilityInfo
from rssphaser.sources.adapters.base import KevFact, SeverityFact

BATCH_SIZE = 500
# A catalog that suddenly loses more entries than this is more likely a bad download than news.
MAX_KEV_REMOVALS_PER_POLL = 25

ORIGIN_COLUMNS = {
    "nvd": ("nvd_severity", "nvd_score"),
    "github": ("github_severity",),
}
KEV_COLUMNS = ("kev_added_on", "kev_ransomware")


@dataclass(frozen=True)
class KevUpdate:
    added: int
    removed: int
    held_removals: int


def facts_for(identifiers: Iterable[str]) -> dict[str, VulnerabilityInfo]:
    """The stored facts for ``identifiers``, keyed by identifier; unknown ids are absent."""
    wanted = list(identifiers)
    found = {}
    for batch in _batches(wanted):
        for info in VulnerabilityInfo.objects.filter(identifier__in=batch):
            found[info.identifier] = info
    return found


def record_severities(facts: list[SeverityFact]) -> int:
    """Store severities, each in its own origin's columns. Returns the number of rows changed."""
    usable = [fact for fact in facts if fact.severity in SEVERITIES]
    infos = facts_for(fact.identifier for fact in usable)
    new_ids, changed_ids = set(), set()
    for fact in usable:
        info = infos.get(fact.identifier)
        if info is None:
            info = infos[fact.identifier] = VulnerabilityInfo(identifier=fact.identifier)
            new_ids.add(fact.identifier)
        if _apply_severity(info, fact):
            changed_ids.add(fact.identifier)
    created = [infos[identifier] for identifier in new_ids]
    updated = [infos[identifier] for identifier in changed_ids - new_ids]
    _save(created, updated, _severity_columns())
    return len(created) + len(updated)


def replace_kev_catalog(entries: list[KevFact]) -> KevUpdate:
    """Make the KEV columns match ``entries``, unless that would drop too many at once."""
    listed = {entry.cve_id: entry for entry in entries}
    existing = facts_for(listed)
    created, updated = [], []
    for entry in listed.values():
        info = existing.get(entry.cve_id)
        if info is None:
            created.append(_new_kev_info(entry))
        elif _apply_kev(info, entry):
            updated.append(info)
    _save(created, updated, [*KEV_COLUMNS, "updated_at"])
    removed, held = _clear_unlisted(set(listed))
    return KevUpdate(added=len(created) + len(updated), removed=removed, held_removals=held)


def _apply_severity(info: VulnerabilityInfo, fact: SeverityFact) -> bool:
    """Set the origin's columns; True when something differs."""
    if fact.origin == "nvd":
        new_values = {"nvd_severity": fact.severity, "nvd_score": fact.score}
    else:
        new_values = {"github_severity": fact.severity}
    return _set_changed(info, new_values)


def _apply_kev(info: VulnerabilityInfo, entry: KevFact) -> bool:
    new_values = {"kev_added_on": entry.added_on, "kev_ransomware": entry.ransomware}
    return _set_changed(info, new_values)


def _set_changed(info: VulnerabilityInfo, new_values: dict) -> bool:
    changed = False
    for column, value in new_values.items():
        if getattr(info, column) != value:
            setattr(info, column, value)
            changed = True
    if changed:
        info.updated_at = timezone.now()  # bulk_update skips auto_now
    return changed


def _new_kev_info(entry: KevFact) -> VulnerabilityInfo:
    info = VulnerabilityInfo(identifier=entry.cve_id)
    _apply_kev(info, entry)
    return info


def _clear_unlisted(listed_ids: set[str]) -> tuple[int, int]:
    """Clear KEV flags for ids no longer listed. Returns (removed, held back)."""
    stale = VulnerabilityInfo.objects.filter(kev_added_on__isnull=False).exclude(
        identifier__in=listed_ids
    )
    stale_ids = list(stale.values_list("identifier", flat=True))
    if len(stale_ids) > MAX_KEV_REMOVALS_PER_POLL:
        return 0, len(stale_ids)
    for batch in _batches(stale_ids):
        VulnerabilityInfo.objects.filter(identifier__in=batch).update(
            kev_added_on=None, kev_ransomware=False, updated_at=timezone.now()
        )
    return len(stale_ids), 0


def _severity_columns() -> list[str]:
    columns = ["updated_at"]
    for origin_columns in ORIGIN_COLUMNS.values():
        columns.extend(origin_columns)
    return columns


def _save(created: list, updated: list, columns: list[str]) -> None:
    VulnerabilityInfo.objects.bulk_create(created, batch_size=BATCH_SIZE)
    VulnerabilityInfo.objects.bulk_update(updated, columns, batch_size=BATCH_SIZE)


def _batches(items: list) -> Iterable[list]:
    for start in range(0, len(items), BATCH_SIZE):
        yield items[start : start + BATCH_SIZE]
