from dataclasses import dataclass

from django.utils.functional import SimpleLazyObject

from rssphaser.accounts.models import WorkspaceMember
from rssphaser.accounts.services import user_workspaces
from rssphaser.core.models import InstanceSettings


def site(request):
    workspaces = []
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        workspaces = list(user_workspaces(user))
    switches = _switches(user)
    return {
        "site_name": "RSSPhaser",
        "user_workspaces": workspaces,
        "collections_enabled": switches.collections,
        # Digests are built from collections: with collections off, digests are off too.
        "digests_enabled": switches.collections and switches.digests,
        # Evaluated only if a template reads it (the Digests entry, once digests are on).
        "digest_workspace_ids": SimpleLazyObject(lambda: _digest_workspace_ids(user)),
    }


def _digest_workspace_ids(user) -> set[int]:
    """The workspaces whose digests and contacts `user` may manage: owner or admin."""
    memberships = WorkspaceMember.objects.filter(user=user, role__in=["owner", "admin"])
    return set(memberships.values_list("workspace_id", flat=True))


@dataclass(frozen=True)
class Switches:
    collections: bool
    digests: bool


def _switches(user) -> Switches:
    # Only signed-in pages show these controls, so anonymous requests skip the query.
    if user is None or not user.is_authenticated:
        return Switches(collections=False, digests=False)
    settings = InstanceSettings.get()
    return Switches(collections=settings.collections_enabled, digests=settings.digests_enabled)
