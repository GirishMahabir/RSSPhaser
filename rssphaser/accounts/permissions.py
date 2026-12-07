from django.http import Http404

from rssphaser.accounts.models import ROLE_RANK, WorkspaceMember


def workspace_role_or_404(user, slug: str, minimum: str = "member") -> WorkspaceMember:
    """Return the user's membership of workspace `slug`, or raise Http404.

    Non-members and members below `minimum` get the same 404 so a workspace's existence is not
    revealed.
    """
    if not user.is_authenticated:
        raise Http404
    membership = (
        WorkspaceMember.objects.select_related("workspace")
        .filter(workspace__slug=slug, user=user)
        .first()
    )
    if membership is None or ROLE_RANK[membership.role] < ROLE_RANK[minimum]:
        raise Http404
    return membership


def member_workspace_or_404(user, slug: str):
    """The workspace `slug` when `user` is a member of it, else Http404."""
    return workspace_role_or_404(user, slug).workspace
