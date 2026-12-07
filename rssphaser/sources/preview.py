"""The seven-day preview: what some rules would have kept of the recent items of sources.

Both the wordlist and the source screens show it; the rules come from ``filtering``.
"""

from dataclasses import dataclass
from datetime import timedelta

from django.utils import timezone

from rssphaser.articles.models import RecentItem
from rssphaser.filtering.engine import RuleSet, match
from rssphaser.filtering.models import KeywordList
from rssphaser.filtering.services import compile_lists
from rssphaser.sources.content import safe_link
from rssphaser.sources.models import Subscription

PREVIEW_DAYS = 7
PREVIEW_MAX_ITEMS = 5000
PREVIEW_MAX_SAMPLES = 20


@dataclass(frozen=True)
class PreviewSample:
    title: str
    link: str
    terms: tuple[str, ...]


@dataclass(frozen=True)
class PreviewResult:
    examined: int
    matched: int
    samples: tuple[PreviewSample, ...]


def preview_recent_items(sources, rule_set: RuleSet) -> PreviewResult:
    """Run the rules over the last seven days of recent items of ``sources`` (a queryset)."""
    since = timezone.now() - timedelta(days=PREVIEW_DAYS)
    items = (
        RecentItem.objects.filter(source__in=sources, fetched_at__gte=since)
        .order_by("-fetched_at", "-id")
        .only("title", "excerpt", "link")[:PREVIEW_MAX_ITEMS]
    )
    matched = 0
    samples = []
    examined = 0
    for item in items:
        examined += 1
        result = match(rule_set, item.title, item.excerpt)
        if result is None:
            continue
        matched += 1
        if len(samples) < PREVIEW_MAX_SAMPLES:
            samples.append(PreviewSample(item.title, safe_link(item.link), result.terms))
    return PreviewResult(examined, matched, tuple(samples))


def preview_list(keyword_list: KeywordList) -> PreviewResult:
    """Run this list alone over the workspace's recent items of the last seven days."""
    subscribed = Subscription.objects.filter(workspace=keyword_list.workspace)
    return preview_recent_items(subscribed.values("source"), compile_lists([keyword_list]))
