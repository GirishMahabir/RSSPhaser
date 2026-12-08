"""Deleting what the instance no longer keeps: old inbox items, removed saves, articles, events,
audit. An article held by a collection is never deleted."""

from datetime import datetime, timedelta

from django.db.models import Count, Exists, OuterRef, Q, QuerySet
from django.utils import timezone

from rssphaser.articles.models import Article, InboxItem, RecentItem
from rssphaser.core.models import AuditEntry, Event, InstanceSettings, ThrottleCounter
from rssphaser.core.throttle import LONGEST_WINDOW_SECONDS
from rssphaser.digests.models import DigestRun, OutboundEmail
from rssphaser.library.models import UNDO_WINDOW, SavedArticle

EVENT_RETENTION_DAYS = 30


def prune(*, now: datetime | None = None) -> dict[str, int]:
    """Apply the retention settings; returns how many rows of each category were deleted."""
    now = now or timezone.now()
    settings = InstanceSettings.get()
    counts = {}
    counts["inbox_items_expired"] = _delete(
        InboxItem.objects.filter(matched_at__lt=now - timedelta(days=settings.retention_inbox_days))
    )
    counts["saved_articles_removed"] = _delete(
        SavedArticle.objects.filter(removed_at__lt=now - UNDO_WINDOW)
    )
    counts["inbox_items_over_limit"] = _prune_inbox_over_limit(settings.retention_inbox_max_items)
    counts["recent_items"] = _delete(
        RecentItem.objects.filter(fetched_at__lt=now - timedelta(days=settings.recent_item_days))
    )
    # After the inbox and the recent items, so the articles they just released go too.
    counts["articles"] = _delete(_articles_no_longer_needed())
    # Events are pruned processed or not: no consumer exists yet, so they would pile up.
    counts["events"] = _delete(
        Event.objects.filter(created_at__lt=now - timedelta(days=EVENT_RETENTION_DAYS))
    )
    counts["audit_entries"] = _delete(
        AuditEntry.objects.filter(
            created_at__lt=now - timedelta(days=settings.retention_audit_days)
        )
    )
    counts["throttle_counters"] = _delete(
        ThrottleCounter.objects.filter(window_start__lt=now.timestamp() - LONGEST_WINDOW_SECONDS)
    )
    counts["outbound_emails"] = _delete(
        OutboundEmail.objects.filter(
            status__in=OutboundEmail.FINAL_STATUSES,
            created_at__lt=now - timedelta(days=settings.retention_email_log_days),
        )
    )
    counts["digest_runs"] = _delete(
        DigestRun.objects.filter(
            status__in=DigestRun.FINAL_STATUSES,
            created_at__lt=now - timedelta(days=settings.retention_digest_runs_days),
        )
    )
    return counts


def _articles_no_longer_needed() -> QuerySet[Article]:
    """Articles in no inbox whose item the source no longer shows. One still in its feed is
    kept, so the pipeline sees it as known and never files it again as a new match."""
    still_in_feed = RecentItem.objects.filter(
        source=OuterRef("source"), dedup_id=OuterRef("dedup_id")
    )
    return Article.objects.filter(inbox_items__isnull=True, saved_in__isnull=True).exclude(
        Exists(still_in_feed)
    )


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
