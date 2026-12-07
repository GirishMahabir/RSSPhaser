"""The live counts behind the dashboard's getting-started checklist."""

from dataclasses import dataclass

from rssphaser.articles.services import unread_count
from rssphaser.feeds.models import FeedLink
from rssphaser.filtering.models import Keyword
from rssphaser.sources.models import Subscription


@dataclass(frozen=True)
class DashboardCounts:
    sources: int
    terms: int
    feed_links: int
    unread: int


def dashboard_counts(workspace, user) -> DashboardCounts:
    return DashboardCounts(
        sources=Subscription.objects.filter(workspace=workspace).count(),
        terms=Keyword.objects.filter(keyword_list__workspace=workspace).count(),
        feed_links=FeedLink.objects.filter(
            user=user, workspace=workspace, revoked_at__isnull=True
        ).count(),
        unread=unread_count(workspace, user),
    )
