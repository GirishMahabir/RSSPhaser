from dataclasses import dataclass

from django.db.models import Q, QuerySet
from django.http import Http404

from rssphaser.accounts.models import WorkspaceMember
from rssphaser.core.models import InstanceSettings
from rssphaser.library.models import Collection, CollectionShare

ROLE_RANK = {"viewer": 1, "editor": 2, "owner": 3}

# What a workspace membership grants on the workspace's own collections.
WORKSPACE_ROLE_TO_COLLECTION_ROLE = {"owner": "owner", "admin": "owner", "member": "editor"}
OWNER_WORKSPACE_ROLES = ("owner", "admin")


@dataclass(frozen=True)
class CollectionAccess:
    collection: Collection
    role: str

    @property
    def can_edit(self) -> bool:
        return ROLE_RANK[self.role] >= ROLE_RANK["editor"]

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"


def can_create_collections(membership) -> bool:
    """Whoever owns a workspace's collections may also create them."""
    return membership.role in OWNER_WORKSPACE_ROLES


def collections_enabled_or_404() -> None:
    if not InstanceSettings.get().collections_enabled:
        raise Http404


def _is_active(user) -> bool:
    return user.is_authenticated and user.is_active


def role_for(user, collection: Collection) -> str | None:
    """The user's role on the collection, or None when they have no access at all."""
    if not _is_active(user):
        return None
    membership = WorkspaceMember.objects.filter(
        workspace_id=collection.workspace_id, user=user
    ).first()
    if membership is not None:
        return WORKSPACE_ROLE_TO_COLLECTION_ROLE[membership.role]
    share = CollectionShare.objects.filter(collection=collection, user=user).first()
    if share is not None:
        return share.role
    return None


def collection_role_or_404(user, pk: int, minimum: str = "viewer") -> CollectionAccess:
    """The user's access to collection `pk`, or Http404.

    An unknown collection, a stranger and a role below `minimum` all get the same 404, so a
    collection's existence is not revealed.
    """
    collections_enabled_or_404()
    if not _is_active(user):
        raise Http404
    collection = Collection.objects.select_related("workspace").filter(pk=pk).first()
    if collection is None:
        raise Http404
    role = role_for(user, collection)
    if role is None or ROLE_RANK[role] < ROLE_RANK[minimum]:
        raise Http404
    return CollectionAccess(collection=collection, role=role)


def _owned_through_workspace(user) -> Q:
    return Q(
        workspace__memberships__user=user, workspace__memberships__role__in=OWNER_WORKSPACE_ROLES
    )


def _edited_through_workspace(user) -> Q:
    return Q(workspace__memberships__user=user, workspace__memberships__role="member")


def _shared_with(user, minimum: str) -> Q:
    roles = [role for role in CollectionShare.Role.values if ROLE_RANK[role] >= ROLE_RANK[minimum]]
    return Q(shares__user=user, shares__role__in=roles)


def collections_for(user, minimum: str = "viewer") -> QuerySet[Collection]:
    """Every collection the user reaches at `minimum` or better, each listed once."""
    if not InstanceSettings.get().collections_enabled or not _is_active(user):
        return Collection.objects.none()
    access = _owned_through_workspace(user)
    if ROLE_RANK[minimum] <= ROLE_RANK["editor"]:
        access |= _edited_through_workspace(user)
        access |= _shared_with(user, minimum)
    return Collection.objects.filter(access).distinct()
