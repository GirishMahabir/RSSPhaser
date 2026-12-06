"""Deleting what the instance no longer keeps: old inbox items, recent items, articles, events."""

from datetime import datetime, timedelta

from django.db.models import Count, Q, QuerySet
from django.utils import timezone

from rssphaser.articles.models import Article, InboxItem, RecentItem
from rssphaser.core.models import Event, InstanceSettings

EVENT_RETENTION_DAYS = 30


def prune(*, now: datetime | None = None) -> dict[str, int]:
    """Apply the retention settings; returns how many rows of each category were deleted."""
    now = now or timezone.now()
    settings = InstanceSettings.get()
    counts = {}
    counts["inbox_items_expired"] = _delete(
        InboxItem.objects.filter(matched_at__lt=now - timedelta(days=settings.retention_inbox_days))
    )
    counts["inbox_items_over_limit"] = _prune_inbox_over_limit(settings.retention_inbox_max_items)
    # After the inbox, so articles whose last inbox item just went are removed too.
    counts["articles"] = _delete(Article.objects.filter(inbox_items__isnull=True))
    counts["recent_items"] = _delete(
        RecentItem.objects.filter(fetched_at__lt=now - timedelta(days=settings.recent_item_days))
    )
    counts["events"] = _delete(
        Event.objects.filter(
            processed_at__isnull=False,
            created_at__lt=now - timedelta(days=EVENT_RETENTION_DAYS),
        )
    )
    return counts


def _prune_inbox_over_limit(limit: int) -> int:
    """Keep each workspace's ``limit`` newest inbox items and delete the rest."""
    deleted = 0
    for workspace_id in _workspaces_over_limit(limit):
        newest_first = InboxItem.objects.filter(workspace_id=workspace_id).order_by(
            "-matched_at", "-pk"
        )
        newest_dropped = newest_first[limit]
        same_time_but_older = Q(matched_at=newest_dropped.matched_at, pk__lte=newest_dropped.pk)
        older = Q(matched_at__lt=newest_dropped.matched_at) | same_time_but_older
        deleted += _delete(newest_first.filter(older))
    return deleted


def _workspaces_over_limit(limit: int) -> list[int]:
    counts = InboxItem.objects.values("workspace_id").annotate(items=Count("pk"))
    return [row["workspace_id"] for row in counts.filter(items__gt=limit)]


def _delete(queryset: QuerySet) -> int:
    """Delete the queryset and return how many of its own rows went (cascades not counted)."""
    _total, per_model = queryset.delete()
    return per_model.get(queryset.model._meta.label, 0)
