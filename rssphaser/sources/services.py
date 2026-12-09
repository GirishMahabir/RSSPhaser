"""Subscribing a workspace to a source, finding the subscriptions that receive items, and
resolving the wordlists that apply to a subscription."""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from rssphaser.accounts.models import WorkspaceMember
from rssphaser.core.quotas import QuotaExceeded, check_room
from rssphaser.filtering.engine import RuleSet
from rssphaser.filtering.models import KeywordList
from rssphaser.filtering.services import compile_lists
from rssphaser.sources.adapters import (
    enabled_adapters,
    get_adapter,
    instance_wide_kinds,
)
from rssphaser.sources.adapters.base import fetch_key
from rssphaser.sources.models import Source, Subscription


class AdapterDisabledError(Exception):
    """The source type exists but the instance administrator has switched it off."""


def subscribe(workspace, kind: str, raw_config: dict, *, label: str = "") -> Subscription:
    """Subscribe the workspace to a source, creating the shared Source on first use.

    Raises UnknownAdapterError, AdapterDisabledError or the adapter's ValidationError.
    An existing subscription is returned unchanged. A new subscription to an existing source
    makes it fetch everything again at once, for the new subscription's backfill.
    """
    subscription, _created = subscribe_with_status(workspace, kind, raw_config, label=label)
    return subscription


def subscribe_with_status(
    workspace,
    kind: str,
    raw_config: dict,
    *,
    label: str = "",
    fetch_now: bool = True,
    check_quota: bool = True,
) -> tuple[Subscription, bool]:
    """Like ``subscribe``, and says whether the subscription is new.

    Raises QuotaExceeded (a ValidationError) when a new subscription would pass the limit.
    ``check_quota=False`` and ``fetch_now=False`` are for the v1 import, a one-off
    administrator operation that neither counts against limits nor touches the network.
    """
    adapter = get_adapter(kind)
    if kind not in enabled_adapters():
        raise AdapterDisabledError(kind)
    config = adapter.canonical_config(raw_config)
    with transaction.atomic():
        source, source_is_new = _get_or_create_source(adapter, config)
        if check_quota:
            _check_subscription_room(workspace, source)
        subscription, created = Subscription.objects.get_or_create(
            workspace=workspace,
            source=source,
            defaults={"label": label or source.display_url},
        )
        if fetch_now and created and not source_is_new:
            _fetch_everything_now(source)
        return subscription, created


@dataclass(frozen=True)
class SubscribeOutcome:
    """What happened to each entry of ``subscribe_each``; every entry is counted once."""

    created: int = 0
    existing: int = 0
    invalid: int = 0
    skipped_for_quota: int = 0  # new subscriptions refused because the workspace is full


def subscribe_each(workspace, kind: str, entries: list[tuple[dict, str]]) -> SubscribeOutcome:
    """Subscribe to every (config, label) entry; a bad entry is counted, not fatal.

    Keeps going after the subscription limit is reached: a later entry the workspace already
    has needs no room, so it must not be counted as skipped.
    Raises AdapterDisabledError when the instance has switched the source type off.
    """
    created = existing = invalid = skipped_for_quota = 0
    for config, label in entries:
        try:
            _subscription, is_new = subscribe_with_status(workspace, kind, config, label=label)
        except QuotaExceeded:  # before ValidationError, which it is a kind of
            skipped_for_quota += 1
        except ValidationError:  # an address with a user name or password, for one
            invalid += 1
        else:
            if is_new:
                created += 1
            else:
                existing += 1
    return SubscribeOutcome(created, existing, invalid, skipped_for_quota)


def _check_subscription_room(workspace, source: Source) -> None:
    """Refuse a subscription that would be new when the workspace is full; an existing one is
    returned as it is, whatever the limit."""
    workspace_subscriptions = Subscription.objects.filter(workspace=workspace)
    if workspace_subscriptions.filter(source=source).exists():
        return
    check_room("subscriptions", used=workspace_subscriptions.count())


def active_subscriptions() -> QuerySet[Subscription]:
    """Enabled subscriptions in workspaces with an active owner; the others receive nothing."""
    active_workspace_ids = WorkspaceMember.objects.filter(
        role=WorkspaceMember.Role.OWNER, user__is_active=True
    ).values("workspace_id")
    return Subscription.objects.filter(enabled=True, workspace__in=active_workspace_ids)


def lists_for(subscription: Subscription) -> list[KeywordList]:
    """The general list (when switched on) followed by the attached lists, each once.

    The lists come with their keywords prefetched, ready for ``compile_lists``.
    """
    applies = Q(subscriptions=subscription)
    general_id = subscription.workspace.general_list_id
    if not subscription.use_general_list:
        general_id = None
    if general_id is not None:
        applies |= Q(pk=general_id)
    lists = (
        KeywordList.objects.filter(applies).distinct().order_by("pk").prefetch_related("keywords")
    )
    general_first = [keyword_list for keyword_list in lists if keyword_list.pk == general_id]
    the_others = [keyword_list for keyword_list in lists if keyword_list.pk != general_id]
    return general_first + the_others


def rule_set_for(subscription: Subscription) -> RuleSet:
    """The compiled rules that decide which items of this source reach the workspace."""
    return compile_lists(lists_for(subscription), keep_all=subscription.keep_all_items)


def ensure_instance_wide_sources() -> int:
    """Create the source of every enabled instance-wide kind (the KEV catalog) when missing, so
    it is polled without any workspace subscribing. Returns how many were created."""
    created = 0
    for kind in instance_wide_kinds():
        adapter = get_adapter(kind)
        _source, source_is_new = _get_or_create_source(
            adapter, adapter.canonical_config(adapter.sample_config)
        )
        created += source_is_new
    return created


def _get_or_create_source(adapter, config: dict) -> tuple[Source, bool]:
    key = fetch_key(adapter.kind, config)
    defaults = {
        "kind": adapter.kind,
        "config": config,
        "display_url": adapter.display_url(config),
        "next_poll_at": timezone.now(),
    }
    # get_or_create re-reads the row when a concurrent subscriber created it first.
    return Source.objects.get_or_create(fetch_key=key, defaults=defaults)


def _fetch_everything_now(source: Source) -> None:
    """Forget the validators and the adapter's cursor and poll the source now, so the next poll
    brings everything it still offers for the new subscription's backfill."""
    source.etag = ""
    source.last_modified = ""
    source.cursor = {}
    source.next_poll_at = timezone.now()
    source.save(update_fields=["etag", "last_modified", "cursor", "next_poll_at"])
