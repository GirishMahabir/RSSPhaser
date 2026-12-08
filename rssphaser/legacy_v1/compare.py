"""Compares which items v1 and v2 matched, for the staging trial's go/no-go check."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from rssphaser.articles.models import InboxItem

from .reader import V1Snapshot


@dataclass(frozen=True)
class Comparison:
    window_start: datetime
    window_end: datetime
    only_in_v1: tuple[str, ...]
    only_in_v2: tuple[str, ...]
    near_edges: tuple[str, ...]
    matched: int


def _earliest_times(pairs) -> dict[str, datetime]:
    """One time per identifier: the earliest, so an id seen twice counts once."""
    times: dict[str, datetime] = {}
    for dedup_id, moment in pairs:
        if dedup_id not in times or moment < times[dedup_id]:
            times[dedup_id] = moment
    return times


def _v1_times(snapshot: V1Snapshot, since: datetime, until: datetime) -> dict[str, datetime]:
    return _earliest_times(
        (match.dedup_id, match.fetched_at)
        for match in snapshot.matches
        if since <= match.fetched_at < until
    )


def _v2_times(owner, since: datetime, until: datetime) -> dict[str, datetime]:
    # A plain read: a report must not create the owner's workspace. No workspace, no items.
    items = InboxItem.objects.filter(
        workspace__personal_owner=owner, matched_at__gte=since, matched_at__lt=until
    )
    return _earliest_times(items.values_list("article__dedup_id", "matched_at"))


def _is_near_edge(moment: datetime, since: datetime, until: datetime, edge: timedelta) -> bool:
    return abs(moment - since) <= edge or abs(until - moment) <= edge


def _split_one_sided(
    times: dict[str, datetime],
    other_times: dict[str, datetime],
    since: datetime,
    until: datetime,
    edge: timedelta,
) -> tuple[list[str], list[str]]:
    """The ids missing on the other side, as (to explain, near a window edge)."""
    to_explain, near_edges = [], []
    for dedup_id, moment in times.items():
        if dedup_id in other_times:
            continue
        near = _is_near_edge(moment, since, until, edge)
        (near_edges if near else to_explain).append(dedup_id)
    return to_explain, near_edges


def compare(
    snapshot: V1Snapshot, owner, *, since: datetime, until: datetime, edge_minutes: int
) -> Comparison:
    """Differences are split in two: ids near a window edge (the two pollers ran at different
    moments, so the other side may simply have matched them just outside the window) and the
    rest, which need an explanation."""
    edge = timedelta(minutes=edge_minutes)
    v1_times = _v1_times(snapshot, since, until)
    v2_times = _v2_times(owner, since, until)
    only_in_v1, near_v1 = _split_one_sided(v1_times, v2_times, since, until, edge)
    only_in_v2, near_v2 = _split_one_sided(v2_times, v1_times, since, until, edge)
    return Comparison(
        window_start=since,
        window_end=until,
        only_in_v1=tuple(sorted(only_in_v1)),
        only_in_v2=tuple(sorted(only_in_v2)),
        near_edges=tuple(sorted(near_v1 + near_v2)),
        matched=len(v1_times.keys() & v2_times.keys()),
    )
