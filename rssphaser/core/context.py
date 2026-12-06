from rssphaser.accounts.models import WorkspaceMember


def site(request):
    memberships = []
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        memberships = list(
            WorkspaceMember.objects.filter(user=user)
            .select_related("workspace")
            .order_by("workspace__name")
        )
    return {"site_name": "RSSPhaser", "user_workspaces": memberships}
