from datetime import UTC, datetime, timedelta

import pytest

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article, InboxItem, RecentItem
from rssphaser.core.models import Event, InstanceSettings
from rssphaser.sources.models import Source
from rssphaser.sources.retention import prune

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


@pytest.fixture
def source(db):
    return Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)


@pytest.fixture
def workspace(db):
    return User.objects.create_user("alice").personal_workspace


def make_inbox_item(source, workspace, dedup_id, *, days_ago=0):
    article, _created = Article.objects.get_or_create(
        source=source, dedup_id=dedup_id, defaults={"title": dedup_id, "content_hash": "b" * 64}
    )
    return InboxItem.objects.create(
        workspace=workspace, article=article, matched_at=NOW - timedelta(days=days_ago)
    )


def test_inbox_items_older_than_the_retention_days_are_removed(source, workspace):
    make_inbox_item(source, workspace, "old", days_ago=91)
    kept = make_inbox_item(source, workspace, "recent", days_ago=89)
    counts = prune(now=NOW)
    assert list(InboxItem.objects.all()) == [kept]
    assert counts["inbox_items_expired"] == 1


def test_each_workspace_keeps_its_newest_items_up_to_the_limit(source, workspace):
    InstanceSettings.objects.update_or_create(pk=1, defaults={"retention_inbox_max_items": 2})
    other = User.objects.create_user("bob").personal_workspace
    make_inbox_item(source, workspace, "oldest", days_ago=3)
    newer = make_inbox_item(source, workspace, "newer", days_ago=2)
    newest = make_inbox_item(source, workspace, "newest", days_ago=1)
    others = [make_inbox_item(source, other, name, days_ago=5) for name in ("a", "b")]
    counts = prune(now=NOW)
    assert set(InboxItem.objects.filter(workspace=workspace)) == {newer, newest}
    assert set(InboxItem.objects.filter(workspace=other)) == set(others)
    assert counts["inbox_items_over_limit"] == 1


def test_articles_without_inbox_items_are_removed(source, workspace):
    make_inbox_item(source, workspace, "expired", days_ago=100)
    kept = make_inbox_item(source, workspace, "kept", days_ago=1)
    Article.objects.create(source=source, dedup_id="orphan", title="T", content_hash="c" * 64)
    counts = prune(now=NOW)
    assert list(Article.objects.all()) == [kept.article]
    assert counts["articles"] == 2


def test_articles_still_in_their_feed_are_kept(source, workspace):
    """An orphan whose item the source still shows is kept, so it is never filed again as new."""
    make_inbox_item(source, workspace, "upstream", days_ago=100)
    RecentItem.objects.create(source=source, dedup_id="upstream", title="T", fetched_at=NOW)
    other_source = Source.objects.create(kind="rss", config={}, fetch_key="b" * 64)
    RecentItem.objects.create(source=other_source, dedup_id="gone", title="T", fetched_at=NOW)
    make_inbox_item(source, workspace, "gone", days_ago=100)
    expired_upstream = make_inbox_item(source, workspace, "expired-upstream", days_ago=100)
    RecentItem.objects.create(
        source=source, dedup_id="expired-upstream", title="T", fetched_at=NOW - timedelta(days=8)
    )
    counts = prune(now=NOW)
    assert InboxItem.objects.count() == 0
    assert [article.dedup_id for article in Article.objects.all()] == ["upstream"]
    assert counts["articles"] == 2
    assert not Article.objects.filter(pk=expired_upstream.article_id).exists()


def test_recent_items_older_than_the_recent_item_days_are_removed(source):
    RecentItem.objects.create(
        source=source, dedup_id="old", title="T", fetched_at=NOW - timedelta(days=8)
    )
    kept = RecentItem.objects.create(
        source=source, dedup_id="new", title="T", fetched_at=NOW - timedelta(days=6)
    )
    counts = prune(now=NOW)
    assert list(RecentItem.objects.all()) == [kept]
    assert counts["recent_items"] == 1


def test_processed_events_older_than_thirty_days_are_removed(db):
    old = NOW - timedelta(days=31)
    Event.objects.create(kind="article.matched", created_at=old, processed_at=old)
    unprocessed = Event.objects.create(kind="article.matched", created_at=old)
    recent = Event.objects.create(
        kind="article.matched", created_at=NOW - timedelta(days=29), processed_at=NOW
    )
    counts = prune(now=NOW)
    assert set(Event.objects.all()) == {unprocessed, recent}
    assert counts["events"] == 1
