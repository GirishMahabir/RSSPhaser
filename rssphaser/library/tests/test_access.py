from datetime import UTC, datetime, timedelta

import pytest
from django.http import Http404

from rssphaser.accounts.models import User, Workspace, WorkspaceMember
from rssphaser.articles.models import Article, InboxItem
from rssphaser.core.models import InstanceSettings
from rssphaser.core.quotas import QuotaExceeded, check_room
from rssphaser.library.models import Collection, CollectionShare, SavedArticle
from rssphaser.library.permissions import (
    collection_role_or_404,
    collections_for,
    role_for,
)
from rssphaser.sources.models import Source
from rssphaser.sources.retention import prune

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice")


@pytest.fixture
def collection(owner):
    return Collection.objects.create(workspace=owner.personal_workspace, name="Reading")


def join(workspace, user, role):
    WorkspaceMember.objects.create(workspace=workspace, user=user, role=role)


def make_saved_article(collection, dedup_id="one", **fields):
    source = Source.objects.get_or_create(kind="rss", config={}, fetch_key="a" * 64)[0]
    article = Article.objects.create(
        source=source, dedup_id=dedup_id, title=dedup_id, content_hash="b" * 64
    )
    return SavedArticle.objects.create(collection=collection, article=article, **fields)


def test_role_for_owner_member_share_and_stranger(collection, owner):
    workspace = collection.workspace
    team_admin = User.objects.create_user("admin")
    team_member = User.objects.create_user("member")
    sharee = User.objects.create_user("sharee")
    stranger = User.objects.create_user("stranger")
    join(workspace, team_admin, "admin")
    join(workspace, team_member, "member")
    CollectionShare.objects.create(collection=collection, user=sharee, role="viewer")
    assert role_for(owner, collection) == "owner"
    assert role_for(team_admin, collection) == "owner"
    assert role_for(team_member, collection) == "editor"
    assert role_for(sharee, collection) == "viewer"
    assert role_for(stranger, collection) is None


def test_role_for_inactive_user_has_none(collection, owner):
    owner.is_active = False
    owner.save()
    assert role_for(owner, collection) is None


def test_collection_role_or_404_hides_existence(collections_on, collection):
    stranger = User.objects.create_user("stranger")
    viewer = User.objects.create_user("viewer")
    CollectionShare.objects.create(collection=collection, user=viewer, role="viewer")
    with pytest.raises(Http404):
        collection_role_or_404(stranger, 999999)
    with pytest.raises(Http404):
        collection_role_or_404(stranger, collection.pk)
    with pytest.raises(Http404):
        collection_role_or_404(viewer, collection.pk, "editor")
    assert collection_role_or_404(viewer, collection.pk).role == "viewer"


def test_switch_off_hides_every_collection(collection, owner):
    with pytest.raises(Http404):
        collection_role_or_404(owner, collection.pk)
    assert not collections_for(owner).exists()


def test_collections_for_lists_own_and_shared_once(collections_on, collection, owner):
    other = User.objects.create_user("bob")
    shared = Collection.objects.create(workspace=other.personal_workspace, name="Shared")
    CollectionShare.objects.create(collection=shared, user=owner, role="viewer")
    Collection.objects.create(workspace=other.personal_workspace, name="Private")
    assert sorted(c.name for c in collections_for(owner)) == ["Reading", "Shared"]
    assert [c.name for c in collections_for(owner, "owner")] == ["Reading"]
    # A member of the owning workspace is an editor there, and a share on top adds no duplicate.
    join(other.personal_workspace, owner, "member")
    names = sorted(c.name for c in collections_for(owner))
    assert names == ["Private", "Reading", "Shared"]


def test_retention_keeps_saved_articles(collection):
    saved = make_saved_article(collection)
    InboxItem.objects.create(
        workspace=collection.workspace, article=saved.article, matched_at=NOW - timedelta(days=200)
    )
    prune(now=NOW)
    assert Article.objects.filter(pk=saved.article_id).exists()


def test_retention_deletes_rows_removed_over_a_day_ago(collection):
    stale = make_saved_article(collection, "stale", removed_at=NOW - timedelta(days=1, minutes=1))
    undoable = make_saved_article(collection, "undoable", removed_at=NOW - timedelta(hours=2))
    live = make_saved_article(collection, "live")
    counts = prune(now=NOW)
    assert counts["saved_articles_removed"] == 1
    assert set(SavedArticle.objects.all()) == {undoable, live}
    assert stale.pk not in SavedArticle.objects.values_list("pk", flat=True)


def test_collection_name_unique_per_workspace_ignoring_case(collection):
    from django.db import IntegrityError, transaction

    with pytest.raises(IntegrityError), transaction.atomic():
        Collection.objects.create(workspace=collection.workspace, name="READING")
    other = Workspace.objects.exclude(pk=collection.workspace_id).first()
    assert other is None or Collection.objects.create(workspace=other, name="Reading")


def test_quota_messages_for_collections_and_rules(db):
    InstanceSettings.objects.update_or_create(
        pk=1,
        defaults={"quota_collections_per_workspace": 2, "quota_auto_save_rules_per_workspace": 1},
    )
    with pytest.raises(QuotaExceeded) as collections:
        check_room("collections", used=2)
    assert "2 collections" in str(collections.value.messages[0])
    with pytest.raises(QuotaExceeded) as rules:
        check_room("auto_save_rules", used=1)
    assert "1 auto-save rule" in str(rules.value.messages[0])
