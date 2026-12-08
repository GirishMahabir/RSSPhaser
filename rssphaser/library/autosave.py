"""Auto-save rules: an owner's wordlists decide which new inbox items land in a collection.

`save_by_rules` runs inside the poll's transaction, so a failure here rolls the whole poll
back like any other storage failure. Every save goes through `items.save_article`.
"""

from dataclasses import dataclass
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, QuerySet
from django.utils import timezone
from django.utils.translation import gettext as _

from rssphaser.articles.models import InboxItem
from rssphaser.core.quotas import check_room
from rssphaser.filtering.engine import RuleSet, match
from rssphaser.filtering.services import compile_lists
from rssphaser.library import items
from rssphaser.library.models import AutoSaveRule, SavedArticle

DEFAULT_RECENT_DAYS = 7


def _validate_in_workspace(workspace, keyword_lists, subscriptions) -> None:
    """Lists and subscriptions of another workspace would let a rule read its wordlists."""
    for keyword_list in keyword_lists:
        if keyword_list.workspace_id != workspace.pk:
            raise ValidationError(_("A wordlist of another workspace cannot be used."))
    for subscription in subscriptions:
        if subscription.workspace_id != workspace.pk:
            raise ValidationError(_("A source of another workspace cannot be used."))


def create_rule(
    collection, *, name, keyword_lists, subscriptions=(), match_in=AutoSaveRule.MatchIn.TITLE_BODY
) -> AutoSaveRule:
    """Create a rule saving into `collection`. The caller has checked that the user owns it."""
    workspace = collection.workspace
    keyword_lists = list(keyword_lists)
    subscriptions = list(subscriptions)
    _validate_in_workspace(workspace, keyword_lists, subscriptions)
    used = AutoSaveRule.objects.filter(workspace=workspace).count()
    check_room("auto_save_rules", used=used)
    with transaction.atomic():
        rule = AutoSaveRule.objects.create(
            workspace=workspace, name=name.strip(), target=collection, match_in=match_in
        )
        rule.keyword_lists.set(keyword_lists)
        rule.subscriptions.set(subscriptions)
    return rule


def set_enabled(rule: AutoSaveRule, enabled: bool) -> None:
    rule.enabled = enabled
    rule.save(update_fields=["enabled"])


def delete_rule(rule: AutoSaveRule) -> None:
    """Rows the rule saved stay; they only lose the link to it (SET_NULL)."""
    rule.delete()


def rules_of(collection) -> QuerySet[AutoSaveRule]:
    """The collection's rules by name, with what the rules table shows loaded."""
    return collection.auto_save_rules.prefetch_related("keyword_lists", "subscriptions").order_by(
        "name", "pk"
    )


@dataclass(frozen=True)
class _ActiveRule:
    """A rule ready to evaluate: its wordlists compiled once, its scope as a set of ids."""

    rule: AutoSaveRule
    rule_set: RuleSet
    scope: frozenset[int]


def _with_lists(rules: QuerySet[AutoSaveRule]) -> QuerySet[AutoSaveRule]:
    return rules.select_related("target").prefetch_related(
        "keyword_lists__keywords", "subscriptions"
    )


def _activate(rule: AutoSaveRule) -> _ActiveRule:
    scope = frozenset(subscription.pk for subscription in rule.subscriptions.all())
    return _ActiveRule(rule, compile_lists(rule.keyword_lists.all()), scope)


def _active_rules_by_workspace(workspace_ids) -> dict[int, list[_ActiveRule]]:
    """The enabled rules of the workspaces whose target is a collection of the same workspace."""
    rules = _with_lists(
        AutoSaveRule.objects.filter(
            workspace_id__in=workspace_ids,
            enabled=True,
            target__workspace_id=F("workspace_id"),
        )
    )
    by_workspace: dict[int, list[_ActiveRule]] = {}
    for rule in rules:
        by_workspace.setdefault(rule.workspace_id, []).append(_activate(rule))
    return by_workspace


def _in_scope(active: _ActiveRule, inbox_item: InboxItem) -> bool:
    """An empty scope means every source; an item whose subscription is gone is in no scope."""
    if not active.scope:
        return True
    return inbox_item.subscription_id in active.scope


def _target_is_own(rule: AutoSaveRule) -> bool:
    """Checked at every evaluation, not only when the rule is loaded: a rule must never write
    into another workspace's collection."""
    return rule.target.workspace_id == rule.workspace_id


def _match_item(active: _ActiveRule, inbox_item: InboxItem):
    article = inbox_item.article
    if active.rule.match_in == AutoSaveRule.MatchIn.TITLE:
        return match(active.rule_set, article.title, "")
    return match(active.rule_set, article.title, article.text)


def _save_if_matching(active: _ActiveRule, inbox_item: InboxItem) -> bool:
    """Save the item into the rule's target when the rule applies; True when newly saved."""
    rule = active.rule
    if not _target_is_own(rule) or not _in_scope(active, inbox_item):
        return False
    result = _match_item(active, inbox_item)
    if result is None:
        return False
    _saved, created = items.save_article(
        rule.target,
        inbox_item.article,
        via=SavedArticle.Via.RULE,
        rule=rule,
        matched_terms=result.terms,
        source_label=items.label_for(inbox_item),
    )
    return created


def _evaluate(inbox_items, active_by_workspace: dict[int, list[_ActiveRule]]) -> int:
    saved = 0
    for inbox_item in inbox_items:
        for active in active_by_workspace.get(inbox_item.workspace_id, ()):
            if _save_if_matching(active, inbox_item):
                saved += 1
    return saved


def _loaded(inbox_items: QuerySet[InboxItem]) -> QuerySet[InboxItem]:
    return inbox_items.select_related("article", "subscription")


def _has_rules_for(inbox_item_ids: list[int]) -> bool:
    """One cheap query: is any of the items' workspaces running an enabled rule? Asked before
    the items are loaded, because loading them reads every article's full text."""
    workspaces = InboxItem.objects.filter(pk__in=inbox_item_ids).values("workspace_id")
    return AutoSaveRule.objects.filter(enabled=True, workspace_id__in=workspaces).exists()


def save_by_rules(inbox_item_ids: list[int], *, collections_enabled: bool) -> int:
    """Run the enabled rules over the new inbox items; returns how many rows were newly saved.
    Does nothing while the collections switch is off. The pipeline passes the switch it already
    read, so a poll never reads the instance settings again."""
    if not inbox_item_ids or not collections_enabled:
        return 0
    if not _has_rules_for(inbox_item_ids):
        return 0
    inbox_items = list(_loaded(InboxItem.objects.filter(pk__in=inbox_item_ids)))
    workspace_ids = {inbox_item.workspace_id for inbox_item in inbox_items}
    return _evaluate(inbox_items, _active_rules_by_workspace(workspace_ids))


def apply_to_recent(rule: AutoSaveRule, days: int = DEFAULT_RECENT_DAYS) -> int:
    """Run one rule over the workspace's inbox items matched in the last `days` days; returns
    how many rows were newly saved."""
    if not rule.enabled:
        return 0
    since = timezone.now() - timedelta(days=days)
    recent = _loaded(
        InboxItem.objects.filter(workspace_id=rule.workspace_id, matched_at__gte=since)
    )
    fresh_rule = _with_lists(AutoSaveRule.objects.filter(pk=rule.pk)).get()
    return _evaluate(recent, {rule.workspace_id: [_activate(fresh_rule)]})
