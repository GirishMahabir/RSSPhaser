"""Putting articles into collections. Manual saves, auto-save rules and links all go through
`save_article`, so position, revival and the `article.saved` event are decided in one place."""

from django.db import transaction
from django.db.models import Exists, Max, OuterRef, Prefetch, Q
from django.utils import timezone

from rssphaser.articles.models import InboxItem
from rssphaser.core.services import record_event
from rssphaser.library.models import UNDO_WINDOW, Comment, SavedArticle
from rssphaser.sources.content import link_host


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
    return link_host(inbox_item.article.link)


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
    fields = _row_fields(
        via=via,
        added_by=added_by,
        rule=rule,
        matched_terms=matched_terms,
        client_note=client_note,
        source_label=source_label,
    )
    with transaction.atomic():
        saved, created = _get_or_create_row(collection, article, fields)
        if created:
            _announce(collection, saved)
            return saved, True
        if saved.removed_at is None:
            _update_note(saved, client_note)
            return saved, False
        if via == SavedArticle.Via.RULE:
            return saved, False
        _revive(saved, collection, fields)
        _announce(collection, saved)
        return saved, True


def _row_fields(*, via, added_by, rule, matched_terms, client_note, source_label) -> dict:
    """The fields a row takes when a save creates or revives it. A revival replaces the rule and
    the matched terms too: they must describe the save that put the row back."""
    return {
        "via": via,
        "added_by": added_by,
        "rule": rule,
        "matched_terms": list(matched_terms),
        "client_note": client_note,
        "source_label": source_label,
    }


def _get_or_create_row(collection, article, fields: dict):
    # get_or_create reads the row again when a concurrent save wins the unique constraint. A
    # callable default is called only when the row is created, so a save that finds the row
    # already there does not pay for the position query.
    defaults = {**fields, "position": lambda: next_position(collection)}
    return SavedArticle.objects.get_or_create(
        collection=collection, article=article, defaults=defaults
    )


def _update_note(saved: SavedArticle, client_note: str) -> None:
    if client_note and client_note != saved.client_note:
        saved.client_note = client_note
        saved.save(update_fields=["client_note"])


def _revive(saved: SavedArticle, collection, fields: dict) -> None:
    fields = {**fields, "position": next_position(collection)}
    if not fields["client_note"]:
        del fields["client_note"]  # a revival without a note keeps the one the row had
    for name, value in fields.items():
        setattr(saved, name, value)
    saved.removed_at = None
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
    inbox_items = (
        InboxItem.objects.filter(workspace=workspace, pk__in=item_ids)
        .select_related("article", "subscription")
        # Saved in the order they reached the inbox, so positions never depend on the database.
        .order_by("pk")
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


def _in_order(collection):
    return collection.saved_articles.filter(live()).order_by("position", "pk")


def visible_items(collection):
    """The rows of the collection that are not removed, in order, with their article and
    comments (and the comment authors) loaded, so a page renders them in a fixed number of
    queries."""
    comments = Comment.objects.select_related("author").order_by("created_at", "pk")
    return (
        _in_order(collection)
        .select_related("article")
        .prefetch_related(Prefetch("comments", queryset=comments))
    )


def set_note(saved: SavedArticle, text: str) -> None:
    """Replace the client note; an empty text clears it."""
    saved.client_note = text
    saved.save(update_fields=["client_note"])


def move_up(saved: SavedArticle) -> None:
    _move_by_one(saved, step=-1)


def move_down(saved: SavedArticle) -> None:
    _move_by_one(saved, step=1)


def _move_by_one(saved: SavedArticle, step: int) -> None:
    """Move the row one place in the direction of `step` among the visible rows."""
    with transaction.atomic():
        move_within(list(_in_order(saved.collection)), saved.pk, step)


def move_within(rows: list, pk: int, step: int) -> None:
    """Move the row `pk` one place in the direction of `step` among `rows` (in display order);
    at either end nothing happens. Positions are renumbered, not swapped, so rows that share a
    position (two saves racing for the next slot) can be ordered too. Digest runs reuse this."""
    ids = [row.pk for row in rows]
    if pk not in ids:
        return
    old_index = ids.index(pk)
    new_index = old_index + step
    if not 0 <= new_index < len(rows):
        return
    rows.insert(new_index, rows.pop(old_index))
    renumber(rows)


def renumber(rows: list) -> None:
    """Give the rows the positions 1, 2, 3... in the given order; unchanged rows are not saved."""
    for position, row in enumerate(rows, start=1):
        if row.position != position:
            row.position = position
            row.save(update_fields=["position"])


def remove(saved: SavedArticle) -> None:
    """Soft-remove: the row stays for UNDO_WINDOW so it can be put back."""
    saved.removed_at = timezone.now()
    saved.save(update_fields=["removed_at"])


def undo_remove(saved: SavedArticle) -> bool:
    """Put a removed row back where it was; False when it is not removed or the window is over."""
    if saved.removed_at is None:
        return False
    if timezone.now() - saved.removed_at > UNDO_WINDOW:
        return False
    saved.removed_at = None
    saved.save(update_fields=["removed_at"])
    return True


def move_to(saved: SavedArticle, target, *, now=None) -> bool:
    """Move the article to another collection; True when the target already held a copy.
    Without a row there yet, this row goes over (comments with it) to the end; with one, that
    row is revived if removed and this row is soft-removed, so nothing is duplicated, and this
    row's note and comments are lost to the retention clean-up.

    A row that arrives in the target counts as newly added there (`added_at`, `article.saved`),
    so the target's digests include it."""
    now = now or timezone.now()
    with transaction.atomic():
        existing = SavedArticle.objects.filter(collection=target, article_id=saved.article_id)
        twin = existing.first()
        if twin is None:
            saved.collection = target
            saved.position = next_position(target)
            saved.added_at = now
            saved.save(update_fields=["collection", "position", "added_at"])
            _announce(target, saved)
            return False
        if twin.removed_at is not None:
            twin.removed_at = None
            twin.position = next_position(target)
            twin.added_at = now
            twin.save(update_fields=["removed_at", "position", "added_at"])
            _announce(target, twin)
        remove(saved)
        return True


def add_comment(saved: SavedArticle, author, text: str) -> Comment:
    return Comment.objects.create(
        saved_article=saved, author=author, author_label=author.get_username(), text=text
    )


def delete_comment(comment: Comment) -> None:
    comment.delete()
