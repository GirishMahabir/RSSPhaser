"""The personal data export: everything a user owns or belongs to, as plain JSON.

Built from a fixed number of queries however much data there is. Secrets never go in: no
feed-link token or hash, password hash, second-factor secret, session or other users' details.
Collections carry only the user's own comments and the number of shares, never who they are with.
Contacts and digests are exported for the workspaces the user manages; the send log is not.
"""

import json
from collections import defaultdict
from datetime import datetime

from django.db.models import Count, Prefetch
from django.utils import timezone

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.accounts.services import user_workspaces
from rssphaser.articles.models import InboxItem
from rssphaser.digests.models import Contact, Digest, DigestRecipient
from rssphaser.digests.notify import OWNER_ROLES
from rssphaser.digests.services import schedule_words
from rssphaser.feeds.models import FeedLink
from rssphaser.filtering.models import KeywordList
from rssphaser.library.items import live
from rssphaser.library.models import Collection, CollectionShare, Comment, SavedArticle
from rssphaser.sources.models import Subscription

FORMAT_NAME = "rssphaser-export"
FORMAT_VERSION = 3


def export_user_data(user: User) -> dict:
    # Sorted here, not by the database: text ordering depends on the collation.
    workspaces = sorted(
        user_workspaces(user), key=lambda workspace: (workspace.name, workspace.slug)
    )
    return {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "exported_at": _iso(timezone.now()),
        "account": _account(user),
        "workspaces": _workspaces(user, workspaces),
        "shared_with_me": _shared_with_me(user),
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
    collections = _collections_by_workspace(user, workspaces)
    managed = _managed(roles, workspaces)
    contacts = _contacts_by_workspace(managed)
    digests = _digests_by_workspace(managed)
    return [
        {
            "name": workspace.name,
            "slug": workspace.slug,
            "role": roles[workspace.pk],
            "wordlists": wordlists[workspace.pk],
            "subscriptions": subscriptions[workspace.pk],
            "inbox_item_count": inbox_counts.get(workspace.pk, 0),
            "collections": collections[workspace.pk],
            "contacts": contacts[workspace.pk],
            "digests": digests[workspace.pk],
        }
        for workspace in workspaces
    ]


def _managed(roles: dict[int, str], workspaces: list) -> list:
    """The workspaces where the user may manage contacts and digests."""
    return [workspace for workspace in workspaces if roles[workspace.pk] in OWNER_ROLES]


def _wordlists_by_workspace(workspaces: list) -> dict[int, list[dict]]:
    general_ids = {workspace.general_list_id for workspace in workspaces}
    lists = KeywordList.objects.filter(workspace__in=workspaces).prefetch_related("keywords")
    grouped = defaultdict(list)
    for keyword_list in sorted(lists, key=lambda item: (item.name, item.pk)):
        grouped[keyword_list.workspace_id].append(_wordlist(keyword_list, general_ids))
    return grouped


def _wordlist(keyword_list: KeywordList, general_ids: set) -> dict:
    terms = [_term(keyword) for keyword in keyword_list.keywords.all()]
    return {
        "name": keyword_list.name,
        "is_general": keyword_list.pk in general_ids,
        "terms": sorted(terms, key=lambda term: (term["term"], term["mode"])),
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
    for subscription in sorted(subscriptions, key=lambda item: (item.label, item.pk)):
        grouped[subscription.workspace_id].append(_subscription(subscription))
    return grouped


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


def _collections_by_workspace(user: User, workspaces: list) -> dict[int, list[dict]]:
    collections = Collection.objects.filter(workspace__in=workspaces).annotate(
        share_count=Count("shares")
    )
    items = _items_by_collection(workspaces)
    comments = _own_comments_by_item(user, workspaces)
    grouped = defaultdict(list)
    for collection in sorted(collections, key=lambda item: (item.name, item.pk)):
        grouped[collection.workspace_id].append(_collection(collection, items, comments))
    return grouped


# What the export writes of a saved article; the article's full text is never loaded.
_SAVED_ARTICLE_FIELDS = (
    "collection",
    "position",
    "client_note",
    "added_at",
    "via",
    "article__title",
    "article__link",
)


def _collection(collection: Collection, items: dict, comments: dict) -> dict:
    return {
        "name": collection.name,
        "description": collection.description,
        "share_count": collection.share_count,
        "items": [_saved_article(saved, comments) for saved in items[collection.pk]],
    }


def _items_by_collection(workspaces: list) -> dict[int, list[SavedArticle]]:
    # Rows in their undo window are as good as gone, so they are not exported.
    rows = (
        SavedArticle.objects.filter(live(), collection__workspace__in=workspaces)
        .select_related("article")
        .only(*_SAVED_ARTICLE_FIELDS)
        .order_by("position", "pk")
    )
    grouped = defaultdict(list)
    for saved in rows:
        grouped[saved.collection_id].append(saved)
    return grouped


def _own_comments_by_item(user: User, workspaces: list) -> dict[int, list[Comment]]:
    comments = Comment.objects.filter(
        live("saved_article__"),
        author=user,
        saved_article__collection__workspace__in=workspaces,
    ).order_by("created_at", "pk")
    grouped = defaultdict(list)
    for comment in comments:
        grouped[comment.saved_article_id].append(comment)
    return grouped


def _saved_article(saved: SavedArticle, comments: dict) -> dict:
    return {
        "title": saved.article.title,
        "link": saved.article.link,
        "client_note": saved.client_note,
        "added_at": _iso(saved.added_at),
        "via": saved.via,
        "my_comments": [
            {"text": comment.text, "created_at": _iso(comment.created_at)}
            for comment in comments[saved.pk]
        ],
    }


def _contacts_by_workspace(workspaces: list) -> dict[int, list[dict]]:
    contacts = Contact.objects.filter(workspace__in=workspaces)
    grouped = defaultdict(list)
    for contact in sorted(contacts, key=lambda item: (item.name, item.pk)):
        grouped[contact.workspace_id].append(_contact(contact))
    return grouped


def _contact(contact: Contact) -> dict:
    return {"name": contact.name, "email": contact.email, "organization": contact.organization}


def _digests_by_workspace(workspaces: list) -> dict[int, list[dict]]:
    recipients = DigestRecipient.objects.select_related("contact")
    digests = (
        Digest.objects.filter(workspace__in=workspaces)
        .annotate(run_count=Count("runs"))
        .prefetch_related("collections", Prefetch("recipients", queryset=recipients))
    )
    grouped = defaultdict(list)
    for digest in sorted(digests, key=lambda item: (item.name, item.pk)):
        grouped[digest.workspace_id].append(_digest(digest))
    return grouped


def _digest(digest: Digest) -> dict:
    names = [collection.name for collection in digest.collections.all()]
    recipients = sorted(digest.recipients.all(), key=lambda item: (item.contact.email, item.pk))
    return {
        "name": digest.name,
        "schedule": schedule_words(digest),
        "mode": digest.mode,
        "subject": digest.subject,
        "intro": digest.intro,
        "collections": sorted(names),
        "recipients": [_recipient(recipient) for recipient in recipients],
        "run_count": digest.run_count,
    }


def _recipient(recipient: DigestRecipient) -> dict:
    return {
        "email": recipient.contact.email,
        "unsubscribed": recipient.unsubscribed_at is not None,
        "unsubscribed_at": _iso(recipient.unsubscribed_at),
    }


def _shared_with_me(user: User) -> list[dict]:
    shares = CollectionShare.objects.filter(user=user).select_related("collection")
    rows = [{"collection": share.collection.name, "role": share.role} for share in shares]
    return sorted(rows, key=lambda row: (row["collection"], row["role"]))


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
