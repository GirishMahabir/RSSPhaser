"""One poll of one source: fetch it, keep what it brings, file matches in each workspace's inbox.

The scheduler calls ``poll_source`` from a thread pool. The fetch runs outside any transaction;
everything the poll writes (items, inbox, events, the source's health) is one transaction.
"""

import logging
import random
import time
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime

from django.db import connection, transaction
from django.db.models import Max
from django.utils import timezone

from rssphaser.articles.models import Article, InboxItem, RecentItem, truncate_excerpt
from rssphaser.core.hashing import sha256_hex
from rssphaser.core.models import InstanceSettings
from rssphaser.core.services import record_event
from rssphaser.filtering.engine import MatchResult, RuleSet, match
from rssphaser.sources.adapters import UnknownAdapterError, get_adapter
from rssphaser.sources.adapters.base import FetchResult, NormalizedItem, SourceAdapter
from rssphaser.sources.content import canonical_url, content_hash, safe_link
from rssphaser.sources.http import FetchError, SafeHttpClient
from rssphaser.sources.models import Source, Subscription
from rssphaser.sources.scheduling import next_poll_at
from rssphaser.sources.services import active_subscriptions, rule_set_for

logger = logging.getLogger(__name__)


def poll_context(source_id: int) -> dict:
    """The ``extra`` for log lines about polling one source."""
    return {"source_id": source_id, "job": "poll"}


MAX_JITTER = 0.1
INTERNAL_ERROR = "internal error"
UNKNOWN_SOURCE_TYPE = "unknown source type"
DEDUP_ID_MAX_LENGTH = Article._meta.get_field("dedup_id").max_length
TITLE_MAX_LENGTH = Article._meta.get_field("title").max_length
AUTHOR_MAX_LENGTH = Article._meta.get_field("author").max_length
URL_MAX_LENGTH = Article._meta.get_field("link").max_length

# FetchResult.state keys stored in their own Source columns; every other key is cursor state.
VALIDATOR_FIELDS = ("etag", "last_modified")

# The Article columns taken from the item; a changed item rewrites all of them.
ARTICLE_CONTENT_FIELDS = (
    "canonical_url",
    "canonical_url_hash",
    "identifiers",
    "title",
    "link",
    "html",
    "text",
    "author",
    "published_at",
    "content_hash",
    "withdrawn",
    "extra",
)

# The Source columns a poll writes; others (config, interval) may be edited during the fetch.
POLL_FIELDS = (
    "etag",
    "last_modified",
    "cursor",
    "next_poll_at",
    "consecutive_failures",
    "last_polled_at",
    "last_status",
    "last_error",
    "last_duration_ms",
    "last_new_items",
    "skipped_by_flood_guard",
)


@dataclass
class PollOutcome:
    """What one poll did."""

    status: str
    new_articles: int
    new_inbox_items: int
    skipped_by_flood_guard: int
    error: str = ""


@dataclass
class _Match:
    """An item that is new to the inbox of one subscription's workspace."""

    item: NormalizedItem
    subscription: Subscription
    result: MatchResult


def poll_source(
    source_id: int,
    *,
    http: SafeHttpClient | None = None,
    now: datetime | None = None,
    rng: random.Random | None = None,
) -> PollOutcome:
    """Fetch the source once, store what it brings, record its health and schedule the next poll.

    Every failure ends as an ``error`` outcome with a back-off, so one source never stops the
    scheduler or keeps its old poll time.
    """
    now = now or timezone.now()
    http = http or SafeHttpClient()
    rng = rng or random.Random()  # noqa: S311 - jitter for scheduling, not for security
    source = Source.objects.get(pk=source_id)
    adapter = _adapter_for(source)

    started = time.monotonic()
    result = _fetch(adapter, source, http)
    duration_ms = round((time.monotonic() - started) * 1000)

    try:
        with transaction.atomic():
            return _save_poll(source, adapter, result, duration_ms, now, rng)
    except Exception:
        # The failed write was rolled back: record the failure on a fresh copy of the source.
        logger.exception(
            "Storing the poll of source %s failed",
            source_id,
            extra=poll_context(source_id),
        )
        source = Source.objects.get(pk=source_id)
        failure = FetchResult("error", error=INTERNAL_ERROR)
        with transaction.atomic():
            return _save_poll(source, adapter, failure, duration_ms, now, rng)


def _adapter_for(source: Source) -> SourceAdapter | None:
    """The source's adapter, or None when its type is no longer installed."""
    try:
        return get_adapter(source.kind)
    except UnknownAdapterError:
        return None


def _fetch(adapter: SourceAdapter | None, source: Source, http: SafeHttpClient) -> FetchResult:
    """The adapter's result; any failure becomes an error result."""
    if adapter is None:
        return FetchResult("error", error=UNKNOWN_SOURCE_TYPE)
    try:
        return adapter.fetch(source, http)
    except FetchError as error:
        return FetchResult("error", error=str(error))
    except Exception:
        # The message could carry anything (a body, a token): log it, store a fixed text.
        logger.exception(
            "The %s adapter failed on source %s",
            source.kind,
            source.pk,
            extra=poll_context(source.pk),
        )
        return FetchResult("error", error=INTERNAL_ERROR)


def _save_poll(
    source: Source,
    adapter: SourceAdapter | None,
    result: FetchResult,
    duration_ms: int,
    now: datetime,
    rng: random.Random,
) -> PollOutcome:
    """Store the fetch result, record the source's health and schedule its next poll."""
    settings = InstanceSettings.get()
    outcome = _store_result(source, result, settings, now)
    _record_health(source, outcome, duration_ms, now)
    source.next_poll_at = _next_poll_at(source, adapter, result, settings, now, rng)
    source.save(update_fields=POLL_FIELDS)
    return outcome


def _store_result(
    source: Source, result: FetchResult, settings: InstanceSettings, now: datetime
) -> PollOutcome:
    if result.status == "not_modified":
        _mark_last_fetch_seen(source, now)
    if result.status != "ok":
        return PollOutcome(
            result.status,
            new_articles=0,
            new_inbox_items=0,
            skipped_by_flood_guard=0,
            error=result.error,
        )
    _remember_state(source, result.state)
    return _store_items(source, result, settings, now)


def _mark_last_fetch_seen(source: Source, now: datetime) -> None:
    """An unchanged feed still holds the items of its last full fetch: mark their recent items
    seen now, so retention knows they are still upstream (see retention.py)."""
    last_fetch = RecentItem.objects.filter(source=source).aggregate(latest=Max("fetched_at"))
    if last_fetch["latest"] is not None:
        last_items = RecentItem.objects.filter(source=source, fetched_at=last_fetch["latest"])
        last_items.update(fetched_at=now)


def _remember_state(source: Source, state: dict) -> None:
    """Validators go to their columns; other keys are merged into the cursor for the next poll."""
    cursor = dict(source.cursor)
    for key, value in state.items():
        if key in VALIDATOR_FIELDS:
            max_length = Source._meta.get_field(key).max_length
            setattr(source, key, _fitting(value, max_length))
        else:
            cursor[key] = value
    source.cursor = cursor


def _store_items(
    source: Source, result: FetchResult, settings: InstanceSettings, now: datetime
) -> PollOutcome:
    """Keep every item as a recent item, update changed articles, file new matches and the
    backfills of new subscriptions."""
    items, too_long = _storable_items(result.items)
    _save_recent_items(source, items, now)
    existing = _existing_articles(source, items)
    _update_changed_articles(existing, items, now)

    subscriptions = list(active_subscriptions().filter(source=source).select_related("workspace"))
    matches = _new_matches(items, subscriptions, existing)
    kept = matches[: settings.flood_guard_per_poll]  # the flood guard, in arrival order
    new_articles = _create_articles(source, kept, existing, now)
    inbox_ids = _create_inbox_items(source, kept, now)
    _record_matched_events(source, inbox_ids)
    _mark_backfilled(subscriptions, now)
    return PollOutcome(
        "ok",
        new_articles=new_articles,
        new_inbox_items=len(kept),
        skipped_by_flood_guard=len(matches) - len(kept),
        error=_skipped_items_error(result.skipped_items, too_long),
    )


def _storable_items(fetched: list[NormalizedItem]) -> tuple[list[NormalizedItem], int]:
    """The items cut to fit the columns, each dedup id once; and how many could not be kept."""
    by_dedup_id = {}
    skipped = 0
    for item in fetched:
        bounded = _bounded(item)
        if bounded is None:
            skipped += 1
        else:
            by_dedup_id.setdefault(bounded.dedup_id, bounded)  # a feed may repeat an entry
    return list(by_dedup_id.values()), skipped


def _bounded(item: NormalizedItem) -> NormalizedItem | None:
    """The item with title and author cut and an oversized link dropped; None when the dedup id
    is too long, since a cut id could merge two items."""
    if len(item.dedup_id) > DEDUP_ID_MAX_LENGTH:
        return None
    # Adapters return safe links already; checked again because canonical_url fails on a bad port.
    link = _fitting(safe_link(item.link), URL_MAX_LENGTH)
    return replace(
        item,
        title=item.title[:TITLE_MAX_LENGTH],
        author=item.author[:AUTHOR_MAX_LENGTH],
        link=link,
    )


def _fitting(value: str, max_length: int) -> str:
    """``value``, or empty when it is too long: a cut URL or validator would mean something else."""
    if len(value) > max_length:
        return ""
    return value


def _skipped_items_error(unreadable: int, too_long: int) -> str:
    """Why items were left out: the adapter could not read them, or their id did not fit."""
    reasons = []
    if unreadable:
        reasons.append(f"{_items(unreadable)} skipped: not readable")
    if too_long:
        too_long_reason = f"identifier longer than {DEDUP_ID_MAX_LENGTH} characters"
        reasons.append(f"{_items(too_long)} skipped: {too_long_reason}")
    return "; ".join(reasons)


def _items(count: int) -> str:
    noun = "item" if count == 1 else "items"
    return f"{count} {noun}"


def _save_recent_items(source: Source, items: list[NormalizedItem], now: datetime) -> None:
    """Insert the items as recent items, updating the ones this source already has."""
    recent_items = [_recent_item(source, item, now) for item in items]
    RecentItem.objects.bulk_create(
        recent_items,
        update_conflicts=True,
        unique_fields=_conflict_target(["source", "dedup_id"]),
        update_fields=["title", "excerpt", "link", "published_at", "fetched_at"],
    )


def _conflict_target(fields: list[str]) -> list[str] | None:
    """``fields`` where the database names the conflicting columns of an upsert. MariaDB's
    ON DUPLICATE KEY UPDATE takes none, and Django refuses them there."""
    if connection.features.supports_update_conflicts_with_target:
        return fields
    return None


def _recent_item(source: Source, item: NormalizedItem, now: datetime) -> RecentItem:
    # bulk_create skips RecentItem.save(), so the excerpt is cut here.
    return RecentItem(
        source=source,
        dedup_id=item.dedup_id,
        title=item.title,
        excerpt=truncate_excerpt(item.text),
        link=item.link,
        published_at=item.published,
        fetched_at=now,
    )


def _existing_articles(source: Source, items: list[NormalizedItem]) -> dict[str, Article]:
    dedup_ids = [item.dedup_id for item in items]
    articles = Article.objects.filter(source=source, dedup_id__in=dedup_ids)
    return {article.dedup_id: article for article in articles}


def _update_changed_articles(
    existing: dict[str, Article], items: list[NormalizedItem], now: datetime
) -> None:
    """Rewrite stored articles that changed at the source, and mark them updated."""
    changed = []
    for item in items:
        article = existing.get(item.dedup_id)
        if article is None:
            continue
        fields = _article_fields(item)
        if not _has_changed(article, fields):
            continue
        for name, value in fields.items():
            setattr(article, name, value)
        article.updated_at = now
        changed.append(article)
    if changed:
        Article.objects.bulk_update(changed, [*ARTICLE_CONTENT_FIELDS, "updated_at"])


def _has_changed(article: Article, fields: dict) -> bool:
    """True when the item differs from the stored article. The content hash covers title, link
    and text only, so an advisory withdrawn without a text change needs the other checks."""
    content_changed = article.content_hash != fields["content_hash"]
    withdrawn_changed = article.withdrawn != fields["withdrawn"]
    extra_changed = article.extra != fields["extra"]
    return content_changed or withdrawn_changed or extra_changed


def _article_fields(item: NormalizedItem) -> dict:
    """The ARTICLE_CONTENT_FIELDS values for an item."""
    canonical = _fitting(canonical_url(item.link), URL_MAX_LENGTH)
    return {
        "canonical_url": canonical,
        "canonical_url_hash": sha256_hex(canonical) if canonical else "",
        "identifiers": list(item.identifiers),
        "title": item.title,
        "link": item.link,
        "html": item.html,
        "text": item.text,
        "author": item.author,
        "published_at": item.published,
        "content_hash": content_hash(item.title, item.link, item.text),
        "withdrawn": bool(item.extra.get("withdrawn")),
        "extra": item.extra,
    }


def _new_matches(
    items: list[NormalizedItem], subscriptions: list[Subscription], existing: dict[str, Article]
) -> list[_Match]:
    """The matches to file, in the order the items arrived."""
    rules = _compiled_rules(subscriptions)
    already_filed = _filed_entries(existing)
    matches = []
    for item in items:
        for subscription, rule_set in rules:
            if not _may_file(item, subscription, existing, already_filed):
                continue
            result = match(rule_set, item.title, item.text)
            if result is not None:
                matches.append(_Match(item, subscription, result))
    return matches


def _may_file(
    item: NormalizedItem,
    subscription: Subscription,
    existing: dict[str, Article],
    already_filed: set[tuple[int, str]],
) -> bool:
    """A new item may go to every subscription. An item with an article goes only to a
    subscription awaiting its backfill whose workspace lacks it, so an inbox item retention
    removed never comes back while the feed still shows the item."""
    if item.dedup_id not in existing:
        return True
    awaits_backfill = subscription.backfilled_at is None
    is_filed = (subscription.workspace_id, item.dedup_id) in already_filed
    return awaits_backfill and not is_filed


def _compiled_rules(subscriptions: list[Subscription]) -> list[tuple[Subscription, RuleSet]]:
    """Each subscription with its rule set, compiled once for the whole poll."""
    return [(subscription, rule_set_for(subscription)) for subscription in subscriptions]


def _filed_entries(existing: dict[str, Article]) -> set[tuple[int, str]]:
    """(workspace id, dedup id) of every inbox item the fetched articles already have."""
    inbox_items = InboxItem.objects.filter(article__in=existing.values())
    return set(inbox_items.values_list("workspace_id", "article__dedup_id"))


def _create_articles(
    source: Source, matches: list[_Match], existing: dict[str, Article], now: datetime
) -> int:
    """Store the matched items that have no article yet; returns how many were stored."""
    new_items = {}
    for new_match in matches:
        item = new_match.item
        if item.dedup_id not in existing:
            new_items[item.dedup_id] = item  # several workspaces can match one item
    articles = [_new_article(source, item, now) for item in new_items.values()]
    Article.objects.bulk_create(articles, ignore_conflicts=True)
    return len(articles)


def _new_article(source: Source, item: NormalizedItem, now: datetime) -> Article:
    return Article(source=source, dedup_id=item.dedup_id, fetched_at=now, **_article_fields(item))


def _create_inbox_items(
    source: Source, matches: list[_Match], now: datetime
) -> dict[Subscription, list[int]]:
    """Create one inbox item per match; returns the new item ids per subscription."""
    article_ids = _article_ids(source, matches)
    inbox_items = []
    created_for = {}
    for new_match in matches:
        article_id = article_ids[new_match.item.dedup_id]
        inbox_items.append(_new_inbox_item(new_match, article_id, now))
        created_for[(new_match.subscription.workspace_id, article_id)] = new_match.subscription
    InboxItem.objects.bulk_create(inbox_items, ignore_conflicts=True)
    return _inbox_ids_by_subscription(created_for)


def _article_ids(source: Source, matches: list[_Match]) -> dict[str, int]:
    """Article ids by dedup id, read back because bulk_create does not return them here."""
    dedup_ids = {new_match.item.dedup_id for new_match in matches}
    articles = Article.objects.filter(source=source, dedup_id__in=dedup_ids)
    return dict(articles.values_list("dedup_id", "pk"))


def _new_inbox_item(new_match: _Match, article_id: int, now: datetime) -> InboxItem:
    return InboxItem(
        workspace_id=new_match.subscription.workspace_id,
        article_id=article_id,
        subscription=new_match.subscription,
        matched_terms=list(new_match.result.terms),
        score=new_match.result.score,
        matched_at=now,
    )


def _inbox_ids_by_subscription(
    created_for: dict[tuple[int, int], Subscription],
) -> dict[Subscription, list[int]]:
    """Inbox item ids read back by (workspace, article), grouped by the subscription that
    matched."""
    article_ids = {article_id for _workspace_id, article_id in created_for}
    rows = InboxItem.objects.filter(article_id__in=article_ids).values_list(
        "pk", "workspace_id", "article_id"
    )
    ids_by_subscription = defaultdict(list)
    for pk, workspace_id, article_id in rows:
        subscription = created_for.get((workspace_id, article_id))
        if subscription is not None:
            ids_by_subscription[subscription].append(pk)
    return ids_by_subscription


def _record_matched_events(source: Source, inbox_ids: dict[Subscription, list[int]]) -> None:
    """One ``article.matched`` event per workspace that received new items."""
    for subscription, item_ids in inbox_ids.items():
        payload = {"inbox_item_ids": sorted(item_ids), "source_id": source.pk}
        record_event("article.matched", workspace=subscription.workspace, payload=payload)


def _mark_backfilled(subscriptions: list[Subscription], now: datetime) -> None:
    """Record that the subscriptions awaiting their backfill have had it with this poll."""
    awaiting_ids = [
        subscription.pk for subscription in subscriptions if subscription.backfilled_at is None
    ]
    Subscription.objects.filter(pk__in=awaiting_ids).update(backfilled_at=now)


def _record_health(source: Source, outcome: PollOutcome, duration_ms: int, now: datetime) -> None:
    source.last_polled_at = now
    source.last_status = outcome.status
    source.last_error = outcome.error
    source.last_duration_ms = duration_ms
    source.last_new_items = outcome.new_articles
    source.skipped_by_flood_guard += outcome.skipped_by_flood_guard
    if outcome.status == "error":
        source.consecutive_failures += 1
    else:
        source.consecutive_failures = 0


def _next_poll_at(
    source: Source,
    adapter: SourceAdapter | None,
    result: FetchResult,
    settings: InstanceSettings,
    now: datetime,
    rng: random.Random,
) -> datetime:
    interval_minutes = source.interval_minutes
    if interval_minutes is None:
        interval_minutes = settings.poll_interval_minutes
    minimum_minutes = 0  # an uninstalled type has no minimum: the interval alone applies
    if adapter is not None:
        minimum_minutes = adapter.minimum_interval_minutes
    return next_poll_at(
        now=now,
        interval_minutes=interval_minutes,
        minimum_minutes=minimum_minutes,
        failures=source.consecutive_failures,
        retry_after_seconds=result.retry_after_seconds,
        jitter=rng.uniform(0, MAX_JITTER),
    )
