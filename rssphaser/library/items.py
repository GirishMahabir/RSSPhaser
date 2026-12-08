"""Putting articles into collections. Manual saves, auto-save rules and links all go through
`save_article`, so position, revival and the `article.saved` event are decided in one place."""

from urllib.parse import urlsplit

from django.db import transaction
from django.db.models import Exists, Max, OuterRef, Q

from rssphaser.articles.models import InboxItem
from rssphaser.core.services import record_event
from rssphaser.library.models import SavedArticle


def live(prefix: str = "") -> Q:
    """Rows that are not in their undo window. Removed rows stay in the table for a day, so
    every count and listing has to leave them out; this is the one definition of "removed"."""
    return Q(**{f"{prefix}removed_at__isnull": True})


def saved_in_workspace(workspace) -> Exists:
    """True for an inbox row whose article sits, not removed, in a collection of the workspace."""
    return Exists(
        SavedArticle.objects.filter(
            live(), article=OuterRef("article"), collection__workspace=workspace
        )
    )


def next_position(collection) -> int:
    """One past the highest position, removed rows included, so a revived row goes last and no
    two rows share a slot."""
    highest = collection.saved_articles.aggregate(highest=Max("position"))["highest"]
    return (highest or 0) + 1


def label_for(inbox_item: InboxItem) -> str:
    """The name to show for where an item came from: its subscription's label, or the article
    link's host once the subscription is gone."""
    if inbox_item.subscription is not None:
        return inbox_item.subscription.label
    return urlsplit(inbox_item.article.link).hostname or ""


def save_article(
    collection,
    article,
    *,
    via,
    added_by=None,
    rule=None,
    matched_terms=(),
    client_note="",
    source_label="",
) -> tuple[SavedArticle, bool]:
    """Put the article into the collection; returns the row and whether it is newly saved.

    A row that is already there stays as it is (only a given note replaces its note). A removed
    row comes back for a manual or link save, but never for a rule: a person removed it on
    purpose. A revival counts as newly saved.
    """
    with transaction.atomic():
        saved, created = _get_or_create_row(
            collection, article, via, added_by, rule, matched_terms, client_note, source_label
        )
        if created:
            _announce(collection, saved)
            return saved, True
        if saved.removed_at is None:
            _update_note(saved, client_note)
            return saved, False
        if via == SavedArticle.Via.RULE:
            return saved, False
        _revive(saved, collection, via, added_by, matched_terms, client_note, source_label)
        _announce(collection, saved)
        return saved, True


def _get_or_create_row(
    collection, article, via, added_by, rule, matched_terms, client_note, source_label
):
    defaults = {
        "via": via,
        "added_by": added_by,
        "rule": rule,
        "matched_terms": list(matched_terms),
        "client_note": client_note,
        "source_label": source_label,
        "position": next_position(collection),
    }
    # get_or_create reads the row again when a concurrent save wins the unique constraint.
    return SavedArticle.objects.get_or_create(
        collection=collection, article=article, defaults=defaults
    )


def _update_note(saved: SavedArticle, client_note: str) -> None:
    if client_note and client_note != saved.client_note:
        saved.client_note = client_note
        saved.save(update_fields=["client_note"])


def _revive(saved, collection, via, added_by, matched_terms, client_note, source_label) -> None:
    saved.removed_at = None
    saved.position = next_position(collection)
    saved.via = via
    saved.added_by = added_by
    saved.matched_terms = list(matched_terms)
    saved.source_label = source_label
    if client_note:
        saved.client_note = client_note
    saved.save()


def _announce(collection, saved: SavedArticle) -> None:
    record_event(
        "article.saved",
        workspace=collection.workspace,
        payload={"collection_id": collection.pk, "saved_article_id": saved.pk},
    )


def save_inbox_items(user, workspace, item_ids, collection, *, client_note="") -> int:
    """Save those inbox items of `workspace` by hand; returns how many were newly saved. Ids that
    are not items of the workspace are ignored."""
    inbox_items = InboxItem.objects.filter(workspace=workspace, pk__in=item_ids).select_related(
        "article", "subscription"
    )
    newly_saved = 0
    for inbox_item in inbox_items:
        _, created = save_article(
            collection,
            inbox_item.article,
            via=SavedArticle.Via.MANUAL,
            added_by=user,
            matched_terms=inbox_item.matched_terms,
            client_note=client_note,
            source_label=label_for(inbox_item),
        )
        if created:
            newly_saved += 1
    return newly_saved
