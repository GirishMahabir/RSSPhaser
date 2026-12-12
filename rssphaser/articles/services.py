"""The inbox: which items a member sees and the read and dismissed marks they keep."""

from datetime import timedelta

from django.db.models import BooleanField, Exists, F, OuterRef, Q, QuerySet, Value
from django.utils import timezone

from rssphaser.articles.models import InboxItem, InboxMark
from rssphaser.articles.priority import signals_for
from rssphaser.articles.vulnerabilities import facts_for
from rssphaser.library.items import saved_in_workspace
from rssphaser.sources.models import Subscription


def _saved_flag(workspace, collections_enabled: bool):
    """Whether a collection of the workspace holds the article; always False, and free of the
    subquery, while the collections switch is off."""
    if collections_enabled:
        return saved_in_workspace(workspace)
    return Value(False, output_field=BooleanField())


def items_for(workspace, user, *, collections_enabled: bool) -> QuerySet[InboxItem]:
    """The workspace's items with this user's `is_read` and `is_dismissed` marks, no others',
    `is_saved` (whether a collection of the workspace holds the article) and `shown_score`: the
    score plus the article's signal bonus, the one number the pages show and the priority order
    sorts by."""
    marks = InboxMark.objects.filter(user=user, item=OuterRef("pk"))
    return (
        InboxItem.objects.filter(workspace=workspace)
        .select_related("article", "subscription")
        .annotate(
            is_read=Exists(marks.filter(read_at__isnull=False)),
            is_dismissed=Exists(marks.filter(dismissed_at__isnull=False)),
            is_saved=_saved_flag(workspace, collections_enabled),
            shown_score=F("score") + F("article__signal_bonus"),
        )
    )


def _newest_first_order() -> tuple:
    """By article date (undated last), then match time, then newest row, so items matched in one
    poll keep the same order on every database."""
    return (F("article__published_at").desc(nulls_last=True), "-matched_at", "-pk")


def newest_first(items: QuerySet[InboxItem]) -> QuerySet[InboxItem]:
    return items.order_by(*_newest_first_order())


def by_priority(items: QuerySet[InboxItem]) -> QuerySet[InboxItem]:
    """Highest score plus signal bonus first (a KEV article leads), newest first among equals."""
    return items.order_by("-shown_score", *_newest_first_order())


def with_signals(items: list[InboxItem]) -> list[InboxItem]:
    """Set `item.signals` (the KEV and severity badges) on each item, reading the facts of the
    whole page in one query."""
    facts = facts_for(_page_identifiers(items))
    for item in items:
        item.signals = signals_for(item.article.identifiers, facts)
    return items


def _page_identifiers(items: list[InboxItem]) -> set[str]:
    return {identifier for item in items for identifier in item.article.identifiers}


def visible_items(workspace, user, *, collections_enabled: bool) -> QuerySet[InboxItem]:
    """The items the user has not dismissed, newest first."""
    items = items_for(workspace, user, collections_enabled=collections_enabled)
    return newest_first(items.filter(is_dismissed=False))


def unread_count(workspace, user) -> int:
    # The count never reads `is_saved`, so it skips that subquery.
    items = visible_items(workspace, user, collections_enabled=False)
    return items.filter(is_read=False).count()


def filter_items(items: QuerySet[InboxItem], workspace, filters: dict) -> QuerySet[InboxItem]:
    """Narrow ``items`` by the valid values of the inbox filter form's ``cleaned_data``."""
    if filters.get("source"):
        items = items.filter(subscription=filters["source"])
    if filters.get("list"):
        subscriptions = _subscriptions_applying(workspace, filters["list"])
        items = items.filter(subscription__in=subscriptions)
    if filters.get("q"):
        text = filters["q"]
        items = items.filter(Q(article__title__icontains=text) | Q(article__text__icontains=text))
    if filters.get("days"):
        since = timezone.now() - timedelta(days=filters["days"])
        items = items.filter(matched_at__gte=since)
    if filters.get("unread"):
        items = items.filter(is_read=False)
    if filters.get("saved"):
        items = items.filter(is_saved=True)
    return items


def _subscriptions_applying(workspace, keyword_list) -> QuerySet[Subscription]:
    """The subscriptions that apply the list. An item does not record which list matched it, so
    the filter works on the subscriptions the list reaches."""
    if keyword_list.pk == workspace.general_list_id:
        return Subscription.objects.filter(workspace=workspace, use_general_list=True)
    return Subscription.objects.filter(workspace=workspace, keyword_lists=keyword_list)


def mark_read(user, workspace, item_ids) -> None:
    _update_marks(user, workspace, item_ids, read_at=timezone.now())


def dismiss(user, workspace, item_ids) -> None:
    _update_marks(user, workspace, item_ids, dismissed_at=timezone.now())


def undo_dismiss(user, workspace, item_ids) -> None:
    _update_marks(user, workspace, item_ids, dismissed_at=None)


def _update_marks(user, workspace, item_ids, **fields) -> None:
    """Set ``fields`` on the user's marks of those items of the workspace, creating the marks."""
    ids = list(
        InboxItem.objects.filter(workspace=workspace, pk__in=item_ids).values_list("pk", flat=True)
    )
    marked = set(
        InboxMark.objects.filter(user=user, item_id__in=ids).values_list("item_id", flat=True)
    )
    new_marks = [InboxMark(user=user, item_id=pk) for pk in ids if pk not in marked]
    InboxMark.objects.bulk_create(new_marks, ignore_conflicts=True)
    InboxMark.objects.filter(user=user, item_id__in=ids).update(**fields)
