import pytest
from django.urls import reverse

from rssphaser.accounts.models import User
from rssphaser.digests.models import Digest
from rssphaser.library import services as library_services
from rssphaser.library import sharing
from rssphaser.library.models import Collection, CollectionShare

pytestmark = pytest.mark.usefixtures("digests_on")


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice", email="alice@example.test")


@pytest.fixture
def workspace(owner):
    return owner.personal_workspace


@pytest.fixture
def collection(workspace):
    return Collection.objects.create(workspace=workspace, name="Reading")


def make_digest(workspace, name, *collections):
    digest = Digest.objects.create(workspace=workspace, name=name, subject=name)
    digest.collections.set(collections)
    return digest


def test_transfer_disables_digests_using_the_collection(rf, owner, workspace, collection):
    bob = User.objects.create_user("bob", email="bob@example.test")
    CollectionShare.objects.create(collection=collection, user=bob, role="editor")
    spare = Collection.objects.create(workspace=workspace, name="Spare")
    shared = make_digest(workspace, "Shared", collection, spare)
    unrelated = make_digest(workspace, "Unrelated", spare)
    request = rf.post("/")
    request.user = owner

    sharing.transfer(collection, bob, request=request)

    shared.refresh_from_db()
    unrelated.refresh_from_db()
    assert shared.enabled is False
    assert shared.next_run_at is None
    assert shared.disabled_reason
    assert list(shared.collections.all()) == [spare]
    assert unrelated.enabled is True


def test_deleting_a_digests_only_collection_disables_it(workspace, collection):
    spare = Collection.objects.create(workspace=workspace, name="Spare")
    lonely = make_digest(workspace, "Lonely", collection)
    covered = make_digest(workspace, "Covered", collection, spare)

    library_services.delete_collection(collection)

    lonely.refresh_from_db()
    covered.refresh_from_db()
    assert lonely.enabled is False
    assert lonely.disabled_reason
    assert covered.enabled is True
    assert list(covered.collections.all()) == [spare]


def test_collection_delete_page_lists_digests(client, owner, workspace, collection):
    make_digest(workspace, "Client weekly", collection)
    client.force_login(owner)

    address = reverse("collection_delete", args=[workspace.slug, collection.pk])
    page = client.get(address).content.decode()

    assert "Client weekly" in page


def test_share_panel_lists_digests_a_transfer_disables(client, owner, workspace, collection):
    make_digest(workspace, "Client weekly", collection)
    bob = User.objects.create_user("bob")
    CollectionShare.objects.create(collection=collection, user=bob, role="editor")
    client.force_login(owner)

    address = reverse("collection_detail", args=[workspace.slug, collection.pk])

    assert "Client weekly" in client.get(address).content.decode()
