import pytest
from django.db import IntegrityError, transaction

from rssphaser.accounts.models import User
from rssphaser.articles.models import (
    EXCERPT_MAX_LENGTH,
    Article,
    InboxItem,
    InboxMark,
    RecentItem,
)
from rssphaser.sources.models import Source, Subscription


@pytest.fixture
def source(db):
    return Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)


@pytest.fixture
def workspace(db):
    return User.objects.create_user("alice").personal_workspace


def make_article(source, dedup_id="one"):
    return Article.objects.create(
        source=source, dedup_id=dedup_id, title="Title", content_hash="b" * 64
    )


def test_article_dedup_id_unique_per_source(source):
    make_article(source)
    with pytest.raises(IntegrityError), transaction.atomic():
        make_article(source)


def test_article_dedup_id_may_repeat_across_sources(source):
    other = Source.objects.create(kind="rss", config={}, fetch_key="c" * 64)
    make_article(source)
    make_article(other)


def test_recent_item_dedup_id_unique_per_source(source):
    RecentItem.objects.create(source=source, dedup_id="one", title="T")
    with pytest.raises(IntegrityError), transaction.atomic():
        RecentItem.objects.create(source=source, dedup_id="one", title="T")


def test_recent_item_excerpt_is_truncated_on_save(source):
    item = RecentItem.objects.create(
        source=source, dedup_id="one", title="T", excerpt="x" * (EXCERPT_MAX_LENGTH + 500)
    )
    item.refresh_from_db()
    assert len(item.excerpt) == EXCERPT_MAX_LENGTH


def test_recent_item_short_excerpt_is_kept(source):
    item = RecentItem.objects.create(source=source, dedup_id="one", title="T", excerpt="short")
    item.refresh_from_db()
    assert item.excerpt == "short"


def test_inbox_item_unique_per_workspace_and_article(source, workspace):
    article = make_article(source)
    InboxItem.objects.create(workspace=workspace, article=article)
    with pytest.raises(IntegrityError), transaction.atomic():
        InboxItem.objects.create(workspace=workspace, article=article)


def test_inbox_mark_unique_per_user_and_item(source, workspace):
    item = InboxItem.objects.create(workspace=workspace, article=make_article(source))
    user = User.objects.get()
    InboxMark.objects.create(user=user, item=item)
    with pytest.raises(IntegrityError), transaction.atomic():
        InboxMark.objects.create(user=user, item=item)


def test_deleting_source_cascades_to_articles_and_inbox_items(source, workspace):
    InboxItem.objects.create(workspace=workspace, article=make_article(source))
    source.delete()
    assert Article.objects.count() == 0
    assert InboxItem.objects.count() == 0


def test_deleting_subscription_keeps_inbox_item(source, workspace):
    subscription = Subscription.objects.create(workspace=workspace, source=source, label="Feed")
    item = InboxItem.objects.create(
        workspace=workspace, article=make_article(source), subscription=subscription
    )
    subscription.delete()
    item.refresh_from_db()
    assert item.subscription is None


def test_deleting_user_removes_inbox_items_and_marks(source, workspace):
    user = User.objects.get()
    item = InboxItem.objects.create(workspace=workspace, article=make_article(source))
    InboxMark.objects.create(user=user, item=item)
    user.delete()
    assert InboxItem.objects.count() == 0
    assert InboxMark.objects.count() == 0
