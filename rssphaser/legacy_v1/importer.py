"""Imports a v1 snapshot into the administrator's personal workspace.

The import is a one-off administrator operation: it never fetches from the network and never
counts against quotas. It can be run again; whatever exists already is left alone.
"""

from dataclasses import dataclass, field

from django.core.exceptions import ValidationError
from django.db import transaction

from rssphaser.accounts.services import ensure_personal_workspace
from rssphaser.articles.building import article_fields, bounded_item
from rssphaser.articles.models import Article, InboxItem
from rssphaser.core.audit import AuditAction, record
from rssphaser.core.hashing import sha256_hex
from rssphaser.core.models import InstanceSettings
from rssphaser.filtering.engine import normalized_key
from rssphaser.filtering.models import Keyword
from rssphaser.filtering.services import ensure_general_list
from rssphaser.legacy_v1.reader import V1MatchRow, V1Snapshot, V1SourceRow
from rssphaser.sources.adapters.base import NormalizedItem
from rssphaser.sources.content import html_to_text, sanitize_html
from rssphaser.sources.models import Source, Subscription
from rssphaser.sources.services import subscribe_with_status

LABEL_MAX_LENGTH = Subscription._meta.get_field("label").max_length

# v1 app_state key -> the InstanceSettings field it sets.
SETTING_FIELDS = {
    "poll_interval_minutes": "poll_interval_minutes",
    "retention_max_matches": "retention_inbox_max_items",
    "retention_max_age_days": "retention_inbox_days",
}


@dataclass(frozen=True)
class ImportReport:
    sources_created: int
    sources_reused: int
    placeholders_created: int
    placeholder_labels: tuple[str, ...]  # which v1 sources stopped polling
    keywords_created: int
    keywords_skipped: int
    articles_created: int
    articles_skipped: int
    inbox_items_created: int
    settings_applied: tuple[str, ...]
    legacy_feed_user: str


@dataclass(frozen=True)
class _SourceCounts:
    subscriptions: dict[int, Subscription]  # by v1 source id
    created: int
    reused: int
    placeholder_labels: tuple[str, ...]


@dataclass
class _MatchCounts:
    placeholder_labels: list[str] = field(default_factory=list)
    articles_created: int = 0
    articles_skipped: int = 0  # already there, or an identifier that does not fit
    inbox_items_created: int = 0


def import_snapshot(snapshot: V1Snapshot, owner, *, actor=None) -> ImportReport:
    """Copy the snapshot into ``owner``'s personal workspace, in one transaction."""
    with transaction.atomic():
        workspace = ensure_personal_workspace(owner)
        sources = _import_sources(snapshot, workspace)
        keywords_created, keywords_skipped = _import_keywords(snapshot, workspace)
        matches = _import_matches(snapshot, workspace, sources.subscriptions)
        settings_applied = _apply_settings(snapshot.settings)
        _set_legacy_feed_user(owner)
        placeholder_labels = sources.placeholder_labels + tuple(matches.placeholder_labels)
        report = ImportReport(
            sources_created=sources.created,
            sources_reused=sources.reused,
            placeholders_created=len(placeholder_labels),
            placeholder_labels=placeholder_labels,
            keywords_created=keywords_created,
            keywords_skipped=keywords_skipped,
            articles_created=matches.articles_created,
            articles_skipped=matches.articles_skipped,
            inbox_items_created=matches.inbox_items_created,
            settings_applied=settings_applied,
            legacy_feed_user=owner.get_username(),
        )
        record(
            AuditAction.V1_IMPORTED,
            actor=actor,
            target=owner.get_username(),
            workspace=workspace,
            detail=_counts(report),
        )
        return report


def _counts(report: ImportReport) -> dict:
    """The report as audit detail: plain numbers and names, nothing from the feeds' content."""
    return {
        name: list(value) if isinstance(value, tuple) else value
        for name, value in vars(report).items()
    }


def _import_sources(snapshot: V1Snapshot, workspace) -> _SourceCounts:
    """Subscribe to every v1 source; one whose address the rss adapter refuses becomes a
    placeholder, so each v1 source is exactly one subscription and none is lost."""
    subscriptions = {}
    created = reused = 0
    placeholder_labels = []
    for row in snapshot.sources:
        try:
            subscription, is_new = subscribe_with_status(
                workspace,
                "rss",
                {"url": row.url},
                label=row.name[:LABEL_MAX_LENGTH],
                fetch_now=False,
                check_quota=False,
            )
        except ValidationError:
            subscription, is_new = _placeholder(workspace, row.id, row.name)
            subscriptions[row.id] = subscription
            if is_new:
                placeholder_labels.append(subscription.label)
            continue
        if is_new:
            created += 1
            _apply_enabled(subscription, row)
        else:
            reused += 1
        subscriptions[row.id] = subscription
    return _SourceCounts(subscriptions, created, reused, tuple(placeholder_labels))


def _apply_enabled(subscription: Subscription, row: V1SourceRow) -> None:
    if subscription.enabled != row.enabled:
        subscription.enabled = row.enabled
        subscription.save(update_fields=["enabled"])


def _import_keywords(snapshot: V1Snapshot, workspace) -> tuple[int, int]:
    """Add each v1 keyword to the general list; returns (created, skipped)."""
    keyword_list = ensure_general_list(workspace)
    known = {normalized_key(term) for term in keyword_list.keywords.values_list("term", flat=True)}
    created = skipped = 0
    for row in snapshot.keywords:
        key = normalized_key(row.term)
        if key in known:
            skipped += 1
            continue
        keyword = Keyword(
            keyword_list=keyword_list,
            term=row.term,
            mode=row.mode,
            kind=Keyword.Kind.INCLUDE,
            weight=1,
            enabled=row.enabled,
        )
        try:
            keyword.full_clean(exclude=["keyword_list"])  # the list is known to exist
        except ValidationError:
            # A term v2 refuses (too long, no letter or digit) must not stop the import.
            skipped += 1
            continue
        known.add(key)  # only now: a refused term must not shadow a later valid one
        keyword.save()
        created += 1
    return created, skipped


def _import_matches(
    snapshot: V1Snapshot, workspace, subscriptions: dict[int, Subscription]
) -> _MatchCounts:
    """File each v1 match as an article and an inbox item, on the subscription of its v1 source.
    A source the matches name but ``subscriptions`` lacks gets a placeholder."""
    names = {row.id: row.name for row in snapshot.sources}
    by_source = dict(subscriptions)  # a copy: the placeholders made here stay local
    counts = _MatchCounts()
    for match in snapshot.matches:
        if match.source_id not in by_source:
            label = names.get(match.source_id) or match.source_name
            subscription, is_new = _placeholder(workspace, match.source_id, label)
            by_source[match.source_id] = subscription
            if is_new:
                counts.placeholder_labels.append(subscription.label)
        _import_match(workspace, by_source[match.source_id], match, counts)
    return counts


def _placeholder(workspace, v1_source_id: int, label: str) -> tuple[Subscription, bool]:
    """A disabled subscription to a source that is never fetched, keeping matches whose source
    is gone. Not made through ``subscribe_with_status``: its address is empty."""
    source, _created = Source.objects.get_or_create(
        fetch_key=sha256_hex(f"v1-archive:{v1_source_id}"),
        defaults={"kind": "rss", "config": {"url": ""}, "display_url": ""},
    )
    label = label or f"Deleted v1 source {v1_source_id}"
    return Subscription.objects.get_or_create(
        workspace=workspace,
        source=source,
        defaults={"label": label[:LABEL_MAX_LENGTH], "enabled": False},
    )


def _import_match(
    workspace, subscription: Subscription, match: V1MatchRow, counts: _MatchCounts
) -> None:
    item = bounded_item(_normalized_item(match))
    if item is None:  # its dedup id does not fit, and a cut id could merge two items
        counts.articles_skipped += 1
        return
    article, article_is_new = Article.objects.get_or_create(
        source=subscription.source,
        dedup_id=item.dedup_id,
        defaults={"fetched_at": match.fetched_at, **article_fields(item)},
    )
    if article_is_new:
        counts.articles_created += 1
    else:
        counts.articles_skipped += 1
    _inbox_item, inbox_is_new = InboxItem.objects.get_or_create(
        workspace=workspace,
        article=article,
        defaults={"subscription": subscription, "matched_at": match.fetched_at},
    )
    if inbox_is_new:
        counts.inbox_items_created += 1


def _normalized_item(match: V1MatchRow) -> NormalizedItem:
    """v1 kept the entry body as HTML; v2 keeps the safe HTML and a plain text of it."""
    return NormalizedItem(
        dedup_id=match.dedup_id,
        title=match.title,
        link=match.link,
        html=sanitize_html(match.body),
        text=html_to_text(match.body),
        author=match.author,
        published=match.published_at,
    )


def _apply_settings(app_state: dict[str, str]) -> tuple[str, ...]:
    """Take over the v1 settings whose value the v2 field accepts. Returns the names set."""
    instance = InstanceSettings.get()
    applied = []
    for v1_key, field_name in SETTING_FIELDS.items():
        value = _valid_value(field_name, app_state.get(v1_key))
        if value is not None:
            setattr(instance, field_name, value)
            applied.append(field_name)
    instance.save()
    return tuple(applied)


def _set_legacy_feed_user(owner) -> None:
    """Make ``owner`` the user whose feed ``/feed.xml`` serves, as v1's feed did."""
    instance = InstanceSettings.get()
    instance.legacy_feed_user = owner
    instance.save()


def _valid_value(field_name: str, raw: str | None) -> int | None:
    """``raw`` as the field's value, or None when it is missing or the field would refuse it."""
    if raw is None:
        return None
    field = InstanceSettings._meta.get_field(field_name)
    try:
        return field.clean(raw, None)  # converts, then runs the field's own validators
    except ValidationError:
        return None
