import pytest
from django.contrib.auth.models import AnonymousUser
from django.http import Http404

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.accounts.permissions import workspace_role_or_404


def test_workspace_role_or_404(db):
    owner = User.objects.create_user("gina")
    outsider = User.objects.create_user("hank")
    slug = owner.personal_workspace.slug
    assert workspace_role_or_404(owner, slug, "owner").role == "owner"
    for user, minimum in ((outsider, "member"), (AnonymousUser(), "member")):
        with pytest.raises(Http404):
            workspace_role_or_404(user, slug, minimum)
    WorkspaceMember.objects.create(workspace=owner.personal_workspace, user=outsider, role="member")
    with pytest.raises(Http404):
        workspace_role_or_404(outsider, slug, "admin")


def test_member_workspace_or_404(db):
    from rssphaser.accounts.permissions import member_workspace_or_404

    owner = User.objects.create_user("ivan")
    outsider = User.objects.create_user("jade")
    slug = owner.personal_workspace.slug
    assert member_workspace_or_404(owner, slug) == owner.personal_workspace
    with pytest.raises(Http404):
        member_workspace_or_404(outsider, slug)
