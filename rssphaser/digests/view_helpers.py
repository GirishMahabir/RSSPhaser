"""What the digest views share."""

from rssphaser.accounts.models import Workspace
from rssphaser.digests.permissions import digest_workspace_or_404

# The navigation entry the digest pages belong to (see includes/nav.html).
NAV_SECTION = "digests"


def load_workspace(request, slug) -> Workspace:
    """The workspace `slug` when digests are on and the viewer owns or administers it; any
    other case is a 404."""
    return digest_workspace_or_404(request.user, slug)
