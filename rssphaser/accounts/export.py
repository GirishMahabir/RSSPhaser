"""The personal data export: everything a user owns or belongs to, as plain JSON.

Built from a fixed number of queries however much data there is. Secrets never go in: no
feed-link token or hash, password hash, second-factor secret, session or other users' details.
"""

import json
from collections import defaultdict
from datetime import datetime

from django.db.models import Count
from django.utils import timezone

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.accounts.services import user_workspaces
from rssphaser.articles.models import InboxItem
from rssphaser.feeds.models import FeedLink
from rssphaser.filtering.models import KeywordList
from rssphaser.sources.models import Subscription

FORMAT_NAME = "rssphaser-export"
FORMAT_VERSION = 1


def export_user_data(user: User) -> dict:
    workspaces = list(user_workspaces(user))
    return {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "exported_at": _iso(timezone.now()),
        "account": _account(user),
        "workspaces": _workspaces(user, workspaces),
        "feed_links": _feed_links(user),
    }


def export_json(user: User) -> str:
    return json.dumps(export_user_data(user), indent=2, ensure_ascii=False, default=str)


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment else None


def _account(user: User) -> dict:
    return {
        "username": user.get_username(),
        "email": user.email,
        "display_name": user.display_name,
        "time_zone": user.time_zone,
        "date_joined": _iso(user.date_joined),
    }


def _workspaces(user: User, workspaces: list) -> list[dict]:
    roles = dict(WorkspaceMember.objects.filter(user=user).values_list("workspace_id", "role"))
    wordlists = _wordlists_by_workspace(workspaces)
    subscriptions = _subscriptions_by_workspace(workspaces)
    inbox_counts = _inbox_counts(workspaces)
    return [
        {
            "name": workspace.name,
            "slug": workspace.slug,
            "role": roles[workspace.pk],
            "wordlists": wordlists[workspace.pk],
            "subscriptions": subscriptions[workspace.pk],
            "inbox_item_count": inbox_counts.get(workspace.pk, 0),
        }
        for workspace in workspaces
    ]


def _wordlists_by_workspace(workspaces: list) -> dict[int, list[dict]]:
    general_ids = {workspace.general_list_id for workspace in workspaces}
    lists = KeywordList.objects.filter(workspace__in=workspaces).prefetch_related("keywords")
    grouped = defaultdict(list)
    for keyword_list in lists:
        grouped[keyword_list.workspace_id].append(_wordlist(keyword_list, general_ids))
    return _sorted_by(grouped, "name")


def _wordlist(keyword_list: KeywordList, general_ids: set) -> dict:
    terms = [_term(keyword) for keyword in keyword_list.keywords.all()]
    return {
        "name": keyword_list.name,
        "is_general": keyword_list.pk in general_ids,
        "terms": sorted(terms, key=lambda term: term["term"]),
    }


def _term(keyword) -> dict:
    return {
        "term": keyword.term,
        "mode": keyword.mode,
        "kind": keyword.kind,
        "weight": keyword.weight,
        "enabled": keyword.enabled,
    }


def _subscriptions_by_workspace(workspaces: list) -> dict[int, list[dict]]:
    subscriptions = (
        Subscription.objects.filter(workspace__in=workspaces)
        .select_related("source")
        .prefetch_related("keyword_lists")
    )
    grouped = defaultdict(list)
    for subscription in subscriptions:
        grouped[subscription.workspace_id].append(_subscription(subscription))
    return _sorted_by(grouped, "label")


def _subscription(subscription: Subscription) -> dict:
    names = [keyword_list.name for keyword_list in subscription.keyword_lists.all()]
    return {
        "label": subscription.label,
        "kind": subscription.source.kind,
        "display_url": subscription.source.display_url,
        "enabled": subscription.enabled,
        "use_general_list": subscription.use_general_list,
        "keep_all_items": subscription.keep_all_items,
        "wordlists": sorted(names),
    }


def _inbox_counts(workspaces: list) -> dict[int, int]:
    rows = (
        InboxItem.objects.filter(workspace__in=workspaces)
        .values("workspace_id")
        .annotate(total=Count("pk"))
        .order_by()
    )
    return {row["workspace_id"]: row["total"] for row in rows}


def _feed_links(user: User) -> list[dict]:
    links = (
        FeedLink.objects.filter(user=user).select_related("workspace").order_by("created_at", "pk")
    )
    return [
        {
            "label": link.label,
            "workspace": link.workspace.slug,
            "created_at": _iso(link.created_at),
            "last_used_at": _iso(link.last_used_at),
            "revoked_at": _iso(link.revoked_at),
        }
        for link in links
    ]


def _sorted_by(grouped: dict, key: str) -> defaultdict:
    """Order each group by ``key`` in Python: the database's text ordering varies by collation."""
    for entries in grouped.values():
        entries.sort(key=lambda entry: entry[key])
    return grouped
