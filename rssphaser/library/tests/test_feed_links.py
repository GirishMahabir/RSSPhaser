import pytest
from django.urls import reverse

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.core.models import AuditEntry
from rssphaser.feeds import services
from rssphaser.feeds.models import FeedLink
from rssphaser.library.models import Collection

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


def address(name, workspace, collection, *args):
    return reverse(name, args=[workspace.slug, collection.pk, *args])


def create(client, workspace, collection, label="Partner"):
    return client.post(address("collection_feed_new", workspace, collection), {"label": label})


def detail(client, workspace, collection):
    return client.get(address("collection_detail", workspace, collection))


def test_owner_creates_link_and_sees_address_once(client, owner, workspace, collection, settings):
    settings.PUBLIC_BASE_URL = "https://news.example.org/"
    client.force_login(owner)

    response = create(client, workspace, collection)

    assert response.status_code == 302
    assert response.url.endswith("#feeds")
    link = FeedLink.objects.get(collection=collection)
    assert link.scope == "collection"
    assert link.user == owner
    first = detail(client, workspace, collection)
    body = first.content.decode()
    token = body.split("https://news.example.org/f/")[1].split("/rss.xml")[0]
    assert services.resolve(token) == link
    assert "no-cache" in first["Cache-Control"] or "no-store" in first["Cache-Control"]
    assert "Anyone with this address can read this collection" in body
    again = detail(client, workspace, collection).content.decode()
    assert token not in again
    assert "Partner" in again
    entry = AuditEntry.objects.get(action="feed_link_created")
    assert entry.detail == {"collection": collection.pk}


def test_blank_label_creates_nothing(client, owner, workspace, collection):
    client.force_login(owner)

    create(client, workspace, collection, label="  ")

    assert not FeedLink.objects.exists()


def test_editor_viewer_and_stranger_get_404(client, owner, workspace, collection):
    editor = User.objects.create_user("erin")
    viewer = User.objects.create_user("vic")
    stranger = User.objects.create_user("sam")
    collection.shares.create(user=editor, role="editor")
    collection.shares.create(user=viewer, role="viewer")
    link, _token = services.create_collection_feed_link(owner, collection, "Partner")

    for person in (editor, viewer, stranger):
        client.force_login(person)
        slug = person.personal_workspace.slug
        new = reverse("collection_feed_new", args=[slug, collection.pk])
        revoke = reverse("collection_feed_revoke", args=[slug, collection.pk, link.pk])
        assert client.post(new, {"label": "x"}).status_code == 404
        assert client.post(revoke).status_code == 404
        if person is not stranger:
            body = client.get(reverse("collection_detail", args=[slug, collection.pk]))
            assert 'id="feeds"' not in body.content.decode()

    assert FeedLink.objects.count() == 1
    assert FeedLink.objects.get().revoked_at is None


def test_any_owner_sees_and_revokes_collection_links(client, owner, workspace, collection):
    colleague = User.objects.create_user("dana")
    WorkspaceMember.objects.create(workspace=workspace, user=colleague, role="admin")
    link, _token = services.create_collection_feed_link(owner, collection, "Partner")
    client.force_login(colleague)

    page = detail(client, workspace, collection).content.decode()
    response = client.post(address("collection_feed_revoke", workspace, collection, link.pk))

    assert "Partner" in page
    assert "alice" in page
    assert response.status_code == 302
    link.refresh_from_db()
    assert link.revoked_at is not None
    assert "Revoked" in detail(client, workspace, collection).content.decode()


def test_link_of_another_collection_is_404(client, owner, workspace, collection):
    other = Collection.objects.create(workspace=workspace, name="Other")
    link, _token = services.create_collection_feed_link(owner, other, "Elsewhere")
    inbox_link, _inbox_token = services.create_feed_link(owner, workspace, "Inbox")
    client.force_login(owner)

    for pk in (link.pk, inbox_link.pk):
        response = client.post(address("collection_feed_revoke", workspace, collection, pk))
        assert response.status_code == 404

    assert not FeedLink.objects.filter(revoked_at__isnull=False).exists()


def test_the_quota_refusal_is_shown_not_raised(client, owner, workspace, collection):
    from rssphaser.core.models import InstanceSettings

    InstanceSettings.objects.filter(pk=1).update(quota_feed_links_per_user=1)
    client.force_login(owner)

    create(client, workspace, collection, "One")
    response = create(client, workspace, collection, "Two")

    assert response.status_code == 302
    assert FeedLink.objects.count() == 1


def test_feed_settings_page_names_the_collection(client, owner, workspace, collection):
    services.create_feed_link(owner, workspace, "Inbox link")
    services.create_collection_feed_link(owner, collection, "Partner")
    client.force_login(owner)

    body = client.get("/settings/feeds/").content.decode()

    assert "Collection: Reading" in body
    assert "Inbox" in body
