from django.db import transaction
from django.db.models import Count, Q, QuerySet

from rssphaser.core.quotas import check_room
from rssphaser.library.models import (
    AutoSaveRule,
    Collection,
    CollectionShare,
    validate_collection_name,
)


def _live_items_count(prefix: str = "") -> Count:
    """Count of saved articles that are not in their undo window. Removed rows stay in the
    table for a day, so every item count has to leave them out."""
    return Count(
        f"{prefix}saved_articles",
        filter=Q(**{f"{prefix}saved_articles__removed_at__isnull": True}),
    )


def create_collection(workspace, name: str, description: str = "") -> Collection:
    """Create a collection; raises ValidationError when the name's key does not fit or the
    workspace already has the most collections allowed (QuotaExceeded)."""
    validate_collection_name(name)
    check_room("collections", used=Collection.objects.filter(workspace=workspace).count())
    return Collection.objects.create(
        workspace=workspace, name=name.strip(), description=description.strip()
    )


def update_collection(collection: Collection, *, name: str, description: str) -> None:
    validate_collection_name(name)
    collection.name = name.strip()
    collection.description = description.strip()
    collection.save(update_fields=["name", "description"])


def collections_with_counts(workspace) -> QuerySet[Collection]:
    """The workspace's collections by name, each with ``item_count``."""
    return (
        Collection.objects.filter(workspace=workspace)
        .annotate(item_count=_live_items_count())
        .order_by("name_key")
    )


def shares_outside_workspaces(user) -> QuerySet[CollectionShare]:
    """The user's shares of collections owned by workspaces they are not a member of, each with
    the collection's ``item_count``. A member reaches their own workspaces' collections through
    the workspace role, so those do not belong under "Shared with you"."""
    return (
        CollectionShare.objects.filter(user=user)
        .exclude(collection__workspace__memberships__user=user)
        .select_related("collection__workspace")
        .annotate(item_count=_live_items_count("collection__"))
        .order_by("collection__name_key")
    )


def item_count(collection: Collection) -> int:
    return collection.saved_articles.filter(removed_at__isnull=True).count()


def collection_usage(collection: Collection) -> list[AutoSaveRule]:
    """What stops working when the collection is deleted: the rules saving into it."""
    return list(collection.auto_save_rules.order_by("name"))


def delete_collection(collection: Collection) -> None:
    """Delete the collection. Rules aimed at it are switched off first, because deleting only
    detaches them (SET_NULL) and a rule without a target must not stay enabled."""
    with transaction.atomic():
        AutoSaveRule.objects.filter(target=collection).update(enabled=False)
        collection.delete()
