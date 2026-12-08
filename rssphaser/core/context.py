from dataclasses import dataclass

from django.utils.functional import SimpleLazyObject

from rssphaser.accounts.models import WorkspaceMember
from rssphaser.accounts.services import user_workspaces
from rssphaser.core.health import FAILING_SOURCE_THRESHOLD
from rssphaser.core.models import InstanceSettings
from rssphaser.digests.models import DigestRun
from rssphaser.sources.models import Subscription


def site(request):
    workspaces = []
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        workspaces = list(user_workspaces(user))
    switches = _switches(user)
    digests_on = switches.collections and switches.digests
    # Evaluated only if a template reads it (the Digests entry, once digests are on).
    manage_ids = SimpleLazyObject(lambda: _digest_workspace_ids(user))
    return {
        "site_name": "RSSPhaser",
        "user_workspaces": workspaces,
        "collections_enabled": switches.collections,
        # Digests are built from collections: with collections off, digests are off too.
        "digests_enabled": digests_on,
        "digest_workspace_ids": manage_ids,
        # The navigation badges: also read only when the Digests entry is shown.
        "drafts_waiting": SimpleLazyObject(lambda: _drafts_waiting(digests_on, manage_ids)),
        "failing_sources_count": SimpleLazyObject(
            lambda: _failing_sources_count(digests_on, manage_ids)
        ),
    }


def _digest_workspace_ids(user) -> set[int]:
    """The workspaces whose digests and contacts `user` may manage: owner or admin."""
    memberships = WorkspaceMember.objects.filter(user=user, role__in=["owner", "admin"])
    return set(memberships.values_list("workspace_id", flat=True))


def _drafts_waiting(digests_on: bool, workspace_ids) -> int:
    """Draft runs of the digests the user manages, or 0 while digests are off."""
    if not digests_on:
        return 0
    drafts = DigestRun.objects.filter(status=DigestRun.Status.DRAFT)
    return drafts.filter(digest__workspace_id__in=workspace_ids).count()


def _failing_sources_count(digests_on: bool, workspace_ids) -> int:
    """Subscriptions, in the workspaces the user manages, whose source keeps failing."""
    if not digests_on:
        return 0
    failing = Subscription.objects.filter(
        source__consecutive_failures__gte=FAILING_SOURCE_THRESHOLD
    )
    return failing.filter(workspace_id__in=workspace_ids).count()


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
