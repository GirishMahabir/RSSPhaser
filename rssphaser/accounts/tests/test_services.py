from django.core.management import call_command
from django.utils import timezone

from rssphaser.accounts.models import User, Workspace, WorkspaceMember
from rssphaser.accounts.services import ensure_personal_workspace
from rssphaser.articles.models import Article, InboxItem, InboxMark
from rssphaser.core.models import Event
from rssphaser.core.services import record_event
from rssphaser.feeds.models import FeedLink
from rssphaser.feeds.services import create_feed_link
from rssphaser.filtering.models import Keyword, KeywordList
from rssphaser.sources.models import Source, Subscription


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


def test_deleting_a_user_deletes_their_whole_workspace_graph(db):
    """Every row hanging off a personal workspace goes with its user; the shared source, the
    article another inbox still holds, and the other workspace stay. Runs on every database."""
    leaving = make_workspace_with_everything("leaving")
    staying = make_workspace_with_everything("staying")

    User.objects.get(username="leaving").delete()

    assert not Workspace.objects.filter(pk=leaving.pk).exists()
    assert not Event.objects.filter(workspace_id=leaving.pk).exists()
    for model in (KeywordList, Keyword, Subscription, InboxItem, InboxMark, FeedLink, Event):
        assert model.objects.count() == ROWS_PER_WORKSPACE[model], model.__name__
    assert Subscription.keyword_lists.through.objects.count() == 1
    assert Workspace.objects.get() == staying
    assert Source.objects.count() == 1
    assert Article.objects.count() == 1


ROWS_PER_WORKSPACE = {
    KeywordList: 2,
    Keyword: 2,
    Subscription: 1,
    InboxItem: 1,
    InboxMark: 1,
    FeedLink: 1,
    Event: 1,
}


def make_workspace_with_everything(username) -> Workspace:
    """A user's workspace with two lists, a subscription to the shared source with a list
    attached, an inbox item the user marked read, a feed link and an event."""
    user = User.objects.create_user(username)
    workspace = user.personal_workspace
    Keyword.objects.create(keyword_list=workspace.general_list, term="linux")
    extra_list = KeywordList.objects.create(workspace=workspace, name="Kernel")
    Keyword.objects.create(keyword_list=extra_list, term="kernel")
    source, _created = Source.objects.get_or_create(
        fetch_key="a" * 64, defaults={"kind": "rss", "config": {"url": "https://e.org/f"}}
    )
    subscription = Subscription.objects.create(workspace=workspace, source=source, label="F")
    subscription.keyword_lists.add(extra_list)
    article, _created = Article.objects.get_or_create(
        source=source, dedup_id="one", defaults={"title": "One", "content_hash": "c" * 64}
    )
    item = InboxItem.objects.create(workspace=workspace, article=article, subscription=subscription)
    InboxMark.objects.create(user=user, item=item, read_at=timezone.now())
    create_feed_link(user, workspace, "Reader")
    record_event("article.matched", workspace=workspace, payload={"inbox_item_ids": [item.pk]})
    return workspace
