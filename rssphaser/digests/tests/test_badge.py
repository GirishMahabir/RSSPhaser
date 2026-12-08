from datetime import UTC, datetime

import pytest
from django.urls import reverse

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.core.models import InstanceSettings
from rssphaser.digests.models import Digest, DigestRun
from rssphaser.sources.models import Source, Subscription

pytestmark = pytest.mark.usefixtures("digests_on")

NOW = datetime(2026, 3, 8, 8, tzinfo=UTC)


def make_draft(workspace, name="Weekly"):
    digest = Digest.objects.create(workspace=workspace, name=name, name_key=name.lower())
    return DigestRun.objects.create(digest=digest, window_end=NOW, subject="s")


def subscribe(workspace, failures, key):
    source = Source.objects.create(
        kind="rss", config={}, fetch_key=key * 64, consecutive_failures=failures
    )
    return Subscription.objects.create(workspace=workspace, source=source, label="Feed")


def home(client, workspace):
    return client.get(reverse("inbox", args=[workspace.slug])).content.decode()


def test_badge_counts_drafts_for_owners_only(client, db):
    owner = User.objects.create_user("alice", email="alice@example.test")
    member = User.objects.create_user("bob", email="bob@example.test")
    workspace = owner.personal_workspace
    WorkspaceMember.objects.create(
        workspace=workspace, user=member, role=WorkspaceMember.Role.MEMBER
    )
    make_draft(workspace, "Weekly")
    make_draft(workspace, "Monthly")
    stranger = User.objects.create_user("carol", email="carol@example.test")
    make_draft(stranger.personal_workspace, "Elsewhere")
    done = make_draft(workspace, "Finished")
    DigestRun.objects.filter(pk=done.pk).update(status="done")

    client.force_login(owner)
    page = home(client, workspace)
    assert "2 drafts waiting" in page
    assert reverse("digest_list", args=[workspace.slug]) in page

    client.force_login(member)
    assert "drafts waiting" not in home(client, workspace)


def test_badge_is_hidden_when_digests_are_off(client, db):
    owner = User.objects.create_user("alice", email="alice@example.test")
    make_draft(owner.personal_workspace)
    InstanceSettings.objects.update(digests_enabled=False)
    client.force_login(owner)
    assert "drafts waiting" not in home(client, owner.personal_workspace)


def test_failing_sources_badge_counts_subscriptions_of_owned_workspaces(client, db):
    owner = User.objects.create_user("alice", email="alice@example.test")
    workspace = owner.personal_workspace
    subscribe(workspace, failures=5, key="a")
    subscribe(workspace, failures=1, key="b")
    other = User.objects.create_user("bob", email="bob@example.test")
    subscribe(other.personal_workspace, failures=9, key="c")

    client.force_login(owner)
    page = home(client, workspace)

    assert "1 failing source" in page
    assert reverse("source_list", args=[workspace.slug]) in page


def test_nothing_is_shown_without_drafts_or_failures(client, db):
    owner = User.objects.create_user("alice", email="alice@example.test")
    client.force_login(owner)
    page = home(client, owner.personal_workspace)
    assert "drafts waiting" not in page and "failing source" not in page
