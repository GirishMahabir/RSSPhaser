from django.http import Http404

from rssphaser.accounts.models import Workspace
from rssphaser.accounts.permissions import workspace_role_or_404
from rssphaser.core.models import InstanceSettings
from rssphaser.digests.models import Contact, Digest, DigestRun, DigestRunItem


def digests_enabled_or_404() -> None:
    """Digests are built from collections, so both switches must be on."""
    settings = InstanceSettings.get()
    if not (settings.collections_enabled and settings.digests_enabled):
        raise Http404


def digest_workspace_or_404(user, slug: str) -> Workspace:
    """The workspace `slug` when the user owns or administers it, else Http404."""
    digests_enabled_or_404()
    return workspace_role_or_404(user, slug, minimum="admin").workspace


def digest_or_404(workspace: Workspace, pk: int) -> Digest:
    return _first_or_404(Digest.objects.filter(workspace=workspace, pk=pk))


def run_or_404(workspace: Workspace, pk: int) -> DigestRun:
    """A run of one of the workspace's own digests."""
    runs = DigestRun.objects.filter(digest__workspace=workspace, pk=pk)
    return _first_or_404(runs.select_related("digest"))


def run_item_or_404(run: DigestRun, pk: int) -> DigestRunItem:
    """An item of this very run."""
    return _first_or_404(run.items.filter(pk=pk))


def contact_or_404(workspace: Workspace, pk: int) -> Contact:
    return _first_or_404(Contact.objects.filter(workspace=workspace, pk=pk))


def _first_or_404(rows):
    row = rows.first()
    if row is None:
        raise Http404
    return row
