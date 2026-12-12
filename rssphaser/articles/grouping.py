"""Grouping: which other sources reported the same thing as an inbox item.

Two items of one workspace group when their articles share a canonical URL or a CVE/GHSA id.
Everything is computed from one bounded read of the workspace's recent items.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db.models import QuerySet
from django.utils import timezone

from rssphaser.articles import services
from rssphaser.articles.models import InboxItem

GROUPING_WINDOW = timedelta(days=30)
GROUPING_SCAN_LIMIT = 5000  # the inbox retention default
MAX_GROUPING_IDENTIFIERS = 3  # a round-up that names more ids says nothing about each of them
MAX_RELATED_SHOWN = 10

type Key = tuple[str, str]


@dataclass(frozen=True)
class Related:
    source_count: int
    item_ids: tuple[int, ...]


def grouping_keys(canonical_url_hash: str, identifiers: Iterable[str]) -> set[Key]:
    """The values that make two articles the same story. Works on plain values, so it serves an
    article and a `values()` row alike."""
    keys = set()
    if canonical_url_hash:
        keys.add(("url", canonical_url_hash))
    identifiers = list(identifiers)
    if len(identifiers) <= MAX_GROUPING_IDENTIFIERS:
        keys.update(("id", identifier) for identifier in identifiers)
    return keys


def related_items(
    workspace, page_items: list[InboxItem], *, now: datetime | None = None
) -> dict[int, Related]:
    """For each page item reported elsewhere, the items of other sources it groups with. Items
    nothing groups with are left out."""
    index = _index_recent_items(workspace, now or timezone.now())
    related = {}
    for item in page_items:
        found = _related_to(item, index)
        if found is not None:
            related[item.pk] = found
    return related


def related_list(workspace, related: Related) -> QuerySet[InboxItem]:
    """The related items to show in a preview, in one query."""
    shown = related.item_ids[:MAX_RELATED_SHOWN]
    items = InboxItem.objects.filter(workspace=workspace, pk__in=shown)
    return services.newest_first(items.select_related("article", "subscription"))


def _index_recent_items(workspace, now: datetime) -> dict[Key, dict[int, int]]:
    """{key: {item pk: source id}} over this workspace's recent items, newest first."""
    rows = (
        InboxItem.objects.filter(workspace=workspace, matched_at__gte=now - GROUPING_WINDOW)
        .order_by("-matched_at", "-pk")
        .values_list(
            "pk", "article__source_id", "article__canonical_url_hash", "article__identifiers"
        )[:GROUPING_SCAN_LIMIT]
    )
    index: dict[Key, dict[int, int]] = {}
    for pk, source_id, url_hash, identifiers in rows:
        for key in grouping_keys(url_hash, identifiers):
            index.setdefault(key, {})[pk] = source_id
    return index


def _related_to(item: InboxItem, index: dict[Key, dict[int, int]]) -> Related | None:
    article = item.article
    others: dict[int, int] = {}
    for key in grouping_keys(article.canonical_url_hash, article.identifiers):
        for pk, source_id in index.get(key, {}).items():
            if source_id != article.source_id:
                others[pk] = source_id
    if not others:
        return None
    return Related(source_count=len(set(others.values())), item_ids=tuple(others))
