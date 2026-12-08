import pytest
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.articles.models import Article
from rssphaser.core.models import InstanceSettings
from rssphaser.library.models import AutoSaveRule, Collection, CollectionShare, SavedArticle
from rssphaser.sources.models import Source

pytestmark = pytest.mark.usefixtures("collections_on")


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice")


@pytest.fixture
def workspace(owner):
    return owner.personal_workspace


@pytest.fixture
def collection(workspace):
    return Collection.objects.create(workspace=workspace, name="Reading")


def url(name, workspace, *args):
    return reverse(name, args=[workspace.slug, *args])


def sign_in(client, user):
    client.force_login(user)
    return client


def join(workspace, user, role):
    WorkspaceMember.objects.create(workspace=workspace, user=user, role=role)


def share(collection, user, role):
    return CollectionShare.objects.create(collection=collection, user=user, role=role)


def save_article(collection, key, **fields):
    source = Source.objects.get_or_create(kind="rss", config={}, fetch_key="a" * 64)[0]
    article = Article.objects.create(source=source, dedup_id=key, title=key, content_hash="b" * 64)
    return SavedArticle.objects.create(collection=collection, article=article, **fields)


def test_owner_creates_renames_and_deletes(client, owner, workspace):
    sign_in(client, owner)

    created = client.post(
        url("collection_new", workspace), {"name": "  Weekly  ", "description": "For Acme"}
    )

    collection = Collection.objects.get(workspace=workspace)
    assert created.status_code == 302
    assert created.url == url("collection_detail", workspace, collection.pk)
    assert (collection.name, collection.description) == ("Weekly", "For Acme")

    renamed = client.post(
        url("collection_edit", workspace, collection.pk), {"name": "Monthly", "description": ""}
    )
    collection.refresh_from_db()
    assert renamed.status_code == 302
    assert (collection.name, collection.description) == ("Monthly", "")

    deleted = client.post(url("collection_delete", workspace, collection.pk))
    assert deleted.status_code == 302
    assert not Collection.objects.exists()


def test_duplicate_and_too_long_names_are_refused(client, owner, workspace, collection):
    sign_in(client, owner)

    duplicate = client.post(url("collection_new", workspace), {"name": "READING"})
    too_long = client.post(url("collection_new", workspace), {"name": "ﷺ" * 60})

    assert duplicate.status_code == 200
    assert "already has a collection" in duplicate.content.decode()
    assert too_long.status_code == 200
    assert "too long once normalized" in too_long.content.decode()
    assert Collection.objects.count() == 1


def test_delete_confirmation_lists_rules_and_deletes_them(client, owner, workspace, collection):
    rule = AutoSaveRule.objects.create(workspace=workspace, name="Linux items", target=collection)
    elsewhere = Collection.objects.create(workspace=workspace, name="Elsewhere")
    other = AutoSaveRule.objects.create(workspace=workspace, name="Unrelated", target=elsewhere)
    sign_in(client, owner)

    page = client.get(url("collection_delete", workspace, collection.pk))

    assert page.status_code == 200
    assert "Linux items" in page.content.decode()
    assert "Unrelated" not in page.content.decode()
    assert Collection.objects.filter(pk=collection.pk).exists()

    client.post(url("collection_delete", workspace, collection.pk))

    assert not AutoSaveRule.objects.filter(pk=rule.pk).exists()
    assert AutoSaveRule.objects.filter(pk=other.pk).exists()


def test_viewer_and_editor_cannot_rename_or_delete(client, workspace, collection):
    viewer = User.objects.create_user("viewer")
    editor = User.objects.create_user("editor")
    share(collection, viewer, "viewer")
    share(collection, editor, "editor")
    member = User.objects.create_user("member")
    join(workspace, member, "member")

    for user in (viewer, editor, member):
        own = user.personal_workspace
        sign_in(client, user)
        edit = client.post(url("collection_edit", own, collection.pk), {"name": "Hijacked"})
        delete_page = client.get(url("collection_delete", own, collection.pk))
        delete = client.post(url("collection_delete", own, collection.pk))
        assert (edit.status_code, delete_page.status_code, delete.status_code) == (404, 404, 404)

    collection.refresh_from_db()
    assert collection.name == "Reading"


def test_non_owner_sees_no_rename_or_delete_controls(client, workspace, collection):
    editor = User.objects.create_user("editor")
    share(collection, editor, "editor")
    sign_in(client, editor)

    page = client.get(url("collection_detail", editor.personal_workspace, collection.pk))

    assert page.status_code == 200
    assert "Delete collection" not in page.content.decode()
    assert page.context["is_owner"] is False


def test_workspace_member_role_cannot_create(client, workspace):
    member = User.objects.create_user("member")
    join(workspace, member, "member")
    sign_in(client, member)

    response = client.post(url("collection_new", workspace), {"name": "Nope"})

    assert response.status_code == 404
    assert not Collection.objects.exists()


def test_stranger_gets_404_on_every_collection_url(client, workspace, collection):
    stranger = User.objects.create_user("stranger")
    sign_in(client, stranger)
    own = stranger.personal_workspace
    pk = collection.pk

    def statuses(target_workspace):
        return [
            client.get(url("collection_list", target_workspace)).status_code,
            client.post(url("collection_new", target_workspace), {"name": "X"}).status_code,
            client.get(url("collection_detail", target_workspace, pk)).status_code,
            client.post(url("collection_edit", target_workspace, pk), {"name": "X"}).status_code,
            client.get(url("collection_delete", target_workspace, pk)).status_code,
            client.post(url("collection_delete", target_workspace, pk)).status_code,
        ]

    # Someone else's workspace slug: 404 for the whole set. Their own slug: the collection
    # itself is still hidden, while the list and create URLs are theirs.
    assert statuses(workspace) == [404] * 6
    assert statuses(own)[2:] == [404] * 4
    assert Collection.objects.filter(pk=pk, name="Reading").exists()


def test_anonymous_is_sent_to_sign_in(client, workspace, collection):
    response = client.get(url("collection_detail", workspace, collection.pk))
    assert response.status_code == 302


def test_list_shows_own_and_shared_with_counts(client, owner, workspace, collection):
    save_article(collection, "one")
    save_article(collection, "two")
    save_article(collection, "gone", removed_at=timezone.now())
    Collection.objects.create(workspace=workspace, name="Empty")
    other = User.objects.create_user("bob")
    shared = Collection.objects.create(workspace=other.personal_workspace, name="Bobs")
    save_article(shared, "three")
    save_article(shared, "removed", removed_at=timezone.now())
    share(shared, owner, "editor")
    # A collection of one's own workspace is not "shared with you", even with a share row.
    share(collection, owner, "viewer")
    sign_in(client, owner)

    response = client.get(url("collection_list", workspace))

    own_counts = {c.name: c.item_count for c in response.context["collections"]}
    assert own_counts == {"Reading": 2, "Empty": 0}
    rows = [(s.collection.name, s.role, s.item_count) for s in response.context["shares"]]
    assert rows == [("Bobs", "editor", 1)]
    assert "Bobs" in response.content.decode()


def test_detail_header_shows_counts_owner_and_share_count(client, owner, workspace, collection):
    save_article(collection, "one")
    save_article(collection, "gone", removed_at=timezone.now())
    share(collection, User.objects.create_user("sam"), "viewer")
    share(collection, User.objects.create_user("lee"), "editor")
    sign_in(client, owner)

    response = client.get(url("collection_detail", workspace, collection.pk))

    html = response.content.decode()
    assert response.context["item_count"] == 1
    assert response.context["share_count"] == 2
    assert workspace.name in html
    for section in ('id="items"', 'id="share"', 'id="rules"'):
        assert section in html
    assert response.context["is_owner"] is True


def test_pages_404_while_switch_off_and_nav_hidden(client, owner, workspace, collection):
    sign_in(client, owner)
    shown = client.get(url("collection_list", workspace))
    assert url("collection_list", workspace) in shown.content.decode()

    InstanceSettings.objects.filter(pk=1).update(collections_enabled=False)

    assert client.get(url("collection_list", workspace)).status_code == 404
    assert client.post(url("collection_new", workspace), {"name": "X"}).status_code == 404
    assert client.get(url("collection_detail", workspace, collection.pk)).status_code == 404
    assert client.get(url("collection_delete", workspace, collection.pk)).status_code == 404
    inbox = client.get(reverse("inbox", args=[workspace.slug]))
    assert url("collection_list", workspace) not in inbox.content.decode()


def test_collection_quota_refusal_is_shown(client, owner, workspace):
    InstanceSettings.objects.filter(pk=1).update(quota_collections_per_workspace=1)
    Collection.objects.create(workspace=workspace, name="First")
    sign_in(client, owner)

    response = client.post(url("collection_new", workspace), {"name": "Second"}, follow=True)

    assert "limited to 1 collections" in response.content.decode()
    assert Collection.objects.count() == 1
