from rssphaser.accounts.services import user_workspaces
from rssphaser.core.models import InstanceSettings


def site(request):
    workspaces = []
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        workspaces = list(user_workspaces(user))
    return {
        "site_name": "RSSPhaser",
        "user_workspaces": workspaces,
        "collections_enabled": _collections_enabled(user),
    }


def _collections_enabled(user) -> bool:
    # Only signed-in pages show collection controls, so anonymous requests skip the query.
    if user is None or not user.is_authenticated:
        return False
    return InstanceSettings.get().collections_enabled
