from rssphaser.accounts.services import user_workspaces


def site(request):
    workspaces = []
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        workspaces = list(user_workspaces(user))
    return {"site_name": "RSSPhaser", "user_workspaces": workspaces}
