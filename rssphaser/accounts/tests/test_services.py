from django.core.management import call_command

from rssphaser.accounts.models import User, Workspace, WorkspaceMember
from rssphaser.accounts.services import ensure_personal_workspace


def test_every_creation_path_gets_one_personal_workspace(db, monkeypatch):
    User.objects.create_user("alice", password="a-long-password-1")
    User.objects.create_superuser("root", password="a-long-password-2")
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", "a-long-password-3")
    call_command("createsuperuser", "--noinput", username="carol", email="carol@example.org")
    for name in ("alice", "root", "carol"):
        user = User.objects.get(username=name)
        assert Workspace.objects.filter(personal_owner=user).count() == 1
        membership = WorkspaceMember.objects.get(user=user, workspace=user.personal_workspace)
        assert membership.role == "owner"


def test_ensure_personal_workspace_is_idempotent(db):
    user = User.objects.create_user("dave")
    assert ensure_personal_workspace(user) == ensure_personal_workspace(user)
    assert Workspace.objects.count() == 1


def test_slug_fallback_and_collisions(db):
    assert User.objects.create_user("ann.lee").personal_workspace.slug == "annlee"
    assert User.objects.create_user("annlee").personal_workspace.slug == "annlee-2"
    assert User.objects.create_user("!!!").personal_workspace.slug == "workspace"
    assert User.objects.create_user("???").personal_workspace.slug == "workspace-2"


def test_deleting_a_user_deletes_the_personal_workspace_on_every_database(db):
    user = User.objects.create_user("goodbye")
    other = User.objects.create_user("stays")
    user.delete()
    assert not Workspace.objects.filter(name="goodbye").exists()
    assert not WorkspaceMember.objects.filter(user_id=user.pk).exists()
    assert other.personal_workspace.memberships.count() == 1
    User.objects.filter(pk=other.pk).delete()
    assert not Workspace.objects.exists()
