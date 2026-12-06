"""Subscribing a workspace to a source, and resolving the wordlists that apply to a subscription."""

from django.db import IntegrityError, transaction
from django.utils import timezone

from rssphaser.filtering.engine import RuleSet
from rssphaser.filtering.models import KeywordList
from rssphaser.filtering.services import compile_lists
from rssphaser.sources.adapters import enabled_adapters, get_adapter
from rssphaser.sources.adapters.base import fetch_key
from rssphaser.sources.models import Source, Subscription


class AdapterDisabledError(Exception):
    """The source type exists but the instance administrator has switched it off."""


def subscribe(workspace, kind: str, raw_config: dict, *, label: str = "") -> Subscription:
    """Subscribe the workspace to a source, creating the shared Source on first use.

    Raises UnknownAdapterError, AdapterDisabledError or the adapter's ValidationError.
    An existing subscription is returned unchanged.
    """
    adapter = get_adapter(kind)
    if kind not in enabled_adapters():
        raise AdapterDisabledError(kind)
    config = adapter.canonical_config(raw_config)
    with transaction.atomic():
        source = _get_or_create_source(adapter, config)
        subscription, _created = Subscription.objects.get_or_create(
            workspace=workspace,
            source=source,
            defaults={"label": label or source.display_url},
        )
    return subscription


def lists_for(subscription: Subscription) -> list[KeywordList]:
    """The general list (when switched on) followed by the attached lists, each once."""
    lists = []
    general_list = subscription.workspace.general_list
    if subscription.use_general_list and general_list is not None:
        lists.append(general_list)
    for keyword_list in subscription.keyword_lists.order_by("pk"):
        if keyword_list not in lists:
            lists.append(keyword_list)
    return lists


def rule_set_for(subscription: Subscription) -> RuleSet:
    """The compiled rules that decide which items of this source reach the workspace."""
    lists = lists_for(subscription)
    keyword_ids = [keyword_list.pk for keyword_list in lists]
    prefetched = KeywordList.objects.prefetch_related("keywords").in_bulk(keyword_ids)
    ordered = [prefetched[pk] for pk in keyword_ids]
    return compile_lists(ordered, keep_all=subscription.keep_all_items)


def _get_or_create_source(adapter, config: dict) -> Source:
    key = fetch_key(adapter.kind, config)
    defaults = {
        "kind": adapter.kind,
        "config": config,
        "display_url": adapter.display_url(config),
        "next_poll_at": timezone.now(),
    }
    try:
        # A savepoint, so losing a creation race does not poison the outer transaction.
        with transaction.atomic():
            source, _created = Source.objects.get_or_create(fetch_key=key, defaults=defaults)
    except IntegrityError:
        source = Source.objects.get(fetch_key=key)
    return source
