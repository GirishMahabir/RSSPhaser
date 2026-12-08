import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.articles.models import Article, InboxItem
from rssphaser.core.models import Event, InstanceSettings
from rssphaser.library import items
from rssphaser.library.models import AutoSaveRule, Collection, CollectionShare, SavedArticle
from rssphaser.sources.models import Source, Subscription

pytestmark = pytest.mark.usefixtures("collections_on")


@pytest.fixture
def user(db):
    return User.objects.create_user("alice")


@pytest.fixture
def workspace(user):
    return user.personal_workspace


@pytest.fixture
def collection(workspace):
    return Collection.objects.create(workspace=workspace, name="Reading")


@pytest.fixture
def subscription(workspace):
    source = Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)
    return Subscription.objects.create(workspace=workspace, source=source, label="Wire")


def add_item(workspace, subscription, name):
    article = Article.objects.create(
        source=subscription.source,
        dedup_id=name,
        title=name,
        link=f"https://example.com/{name}",
        content_hash="b" * 64,
        published_at=timezone.now(),
    )
    return InboxItem.objects.create(
        workspace=workspace, article=article, subscription=subscription, matched_terms=["x"]
    )


def inbox_url(workspace):
    return reverse("inbox", kwargs={"slug": workspace.slug})


def save_url(workspace, item):
    return reverse("inbox_save", kwargs={"slug": workspace.slug, "pk": item.pk})


def bulk_url(workspace):
    return reverse("inbox_bulk", kwargs={"slug": workspace.slug})


def test_save_single_item_with_note(client, user, workspace, collection, subscription):
    item = add_item(workspace, subscription, "one")
    client.force_login(user)

    response = client.post(
        save_url(workspace, item), {"collection": collection.pk, "client_note": "For Acme"}
    )

    assert response.status_code == 302
    saved = SavedArticle.objects.get(collection=collection)
    assert saved.article_id == item.article_id
    assert saved.client_note == "For Acme"
    assert saved.via == "manual"
    assert saved.added_by == user
    assert saved.source_label == "Wire"
    followed = client.get(inbox_url(workspace))
    assert "Reading" in [str(message) for message in followed.context["messages"]][0]


def test_bulk_save_selected(client, user, workspace, collection, subscription):
    first = add_item(workspace, subscription, "one")
    second = add_item(workspace, subscription, "two")
    add_item(workspace, subscription, "three")
    client.force_login(user)

    client.post(
        bulk_url(workspace),
        {"action": "save", "collection": collection.pk, "ids": [first.pk, second.pk]},
    )

    saved = SavedArticle.objects.filter(collection=collection).order_by("position")
    assert [row.article_id for row in saved] == [first.article_id, second.article_id]
    assert [row.position for row in saved] == [1, 2]


def test_saving_twice_keeps_one_row(client, user, workspace, collection, subscription):
    item = add_item(workspace, subscription, "one")
    client.force_login(user)

    client.post(save_url(workspace, item), {"collection": collection.pk, "client_note": "first"})
    client.post(save_url(workspace, item), {"collection": collection.pk})
    client.post(save_url(workspace, item), {"collection": collection.pk, "client_note": "second"})

    saved = SavedArticle.objects.get(collection=collection)
    assert saved.client_note == "second"
    assert Event.objects.filter(kind="article.saved").count() == 1


def test_removed_row_is_revived_by_hand_but_not_by_rule(collection, subscription, workspace):
    article = add_item(workspace, subscription, "one").article
    saved, _ = items.save_article(collection, article, via="manual")
    other, _ = items.save_article(
        collection, add_item(workspace, subscription, "two").article, via="manual"
    )
    SavedArticle.objects.filter(pk=saved.pk).update(removed_at=timezone.now())

    again, created_by_rule = items.save_article(collection, article, via="rule")
    assert not created_by_rule
    again.refresh_from_db()
    assert again.removed_at is not None

    revived, created = items.save_article(collection, article, via="manual")
    assert created
    assert revived.pk == saved.pk
    assert revived.removed_at is None
    assert revived.position > other.position
    assert items.next_position(collection) == revived.position + 1


def test_save_into_shared_collection_as_editor_but_not_as_viewer(client, workspace, subscription):
    owner_of_other = User.objects.create_user("bob")
    shared = Collection.objects.create(workspace=owner_of_other.personal_workspace, name="Shared")
    item = add_item(workspace, subscription, "one")
    reader = workspace.memberships.get().user
    client.force_login(reader)
    share = CollectionShare.objects.create(collection=shared, user=reader, role="viewer")

    refused = client.post(save_url(workspace, item), {"collection": shared.pk})
    assert refused.status_code == 404
    assert not SavedArticle.objects.exists()

    share.role = "editor"
    share.save()
    allowed = client.post(save_url(workspace, item), {"collection": shared.pk})
    assert allowed.status_code == 302
    assert SavedArticle.objects.get().collection == shared


def test_save_refuses_other_workspaces_items(client, user, workspace, collection, subscription):
    stranger = User.objects.create_user("bob")
    other_source = Source.objects.create(kind="rss", config={}, fetch_key="c" * 64)
    other_subscription = Subscription.objects.create(
        workspace=stranger.personal_workspace, source=other_source, label="Other"
    )
    foreign = add_item(stranger.personal_workspace, other_subscription, "foreign")
    own = add_item(workspace, subscription, "own")
    client.force_login(user)

    single = client.post(save_url(workspace, foreign), {"collection": collection.pk})
    client.post(
        bulk_url(workspace),
        {"action": "save", "collection": collection.pk, "ids": [foreign.pk, own.pk]},
    )

    assert single.status_code == 404
    saved = SavedArticle.objects.get(collection=collection)
    assert saved.article_id == own.article_id


def test_save_refuses_unknown_or_malformed_collection(client, user, workspace, subscription):
    item = add_item(workspace, subscription, "one")
    client.force_login(user)

    missing = client.post(save_url(workspace, item), {})
    garbage = client.post(save_url(workspace, item), {"collection": "abc"})
    bulk = client.post(bulk_url(workspace), {"action": "save", "ids": [item.pk]})

    assert (missing.status_code, garbage.status_code, bulk.status_code) == (404, 404, 404)


def test_saved_filter_and_chip(client, user, workspace, collection, subscription):
    saved_item = add_item(workspace, subscription, "kept")
    removed_item = add_item(workspace, subscription, "dropped")
    plain_item = add_item(workspace, subscription, "plain")
    items.save_article(collection, saved_item.article, via="manual")
    gone, _ = items.save_article(collection, removed_item.article, via="manual")
    SavedArticle.objects.filter(pk=gone.pk).update(removed_at=timezone.now())
    client.force_login(user)

    everything = client.get(inbox_url(workspace))
    only_saved = client.get(inbox_url(workspace) + "?saved=on")

    flags = {item.pk: item.is_saved for item in everything.context["page"].object_list}
    assert flags == {saved_item.pk: True, removed_item.pk: False, plain_item.pk: False}
    assert [i.pk for i in only_saved.context["page"].object_list] == [saved_item.pk]
    assert "Saved" in everything.content.decode()


def test_saved_chip_and_flag_are_off_while_switch_off(
    client, user, workspace, collection, subscription
):
    item = add_item(workspace, subscription, "kept")
    items.save_article(collection, item.article, via="manual")
    InstanceSettings.objects.update_or_create(pk=1, defaults={"collections_enabled": False})
    client.force_login(user)

    with CaptureQueriesContext(connection) as queries:
        page = client.get(inbox_url(workspace) + "?saved=on")

    flags = [row.is_saved for row in page.context["page"].object_list]
    assert flags == []  # nothing counts as saved, so the filter finds nothing
    assert 'class="chip saved"' not in page.content.decode()
    assert not [query for query in queries if "library_savedarticle" in query["sql"]]


def test_saved_filter_ignores_other_workspaces_collections(client, user, workspace, subscription):
    other = User.objects.create_user("bob")
    foreign = Collection.objects.create(workspace=other.personal_workspace, name="Theirs")
    item = add_item(workspace, subscription, "one")
    items.save_article(foreign, item.article, via="manual")
    client.force_login(user)

    response = client.get(inbox_url(workspace) + "?saved=on")

    assert list(response.context["page"].object_list) == []


def test_inbox_note_over_the_limit_saves_nothing(client, user, workspace, collection, subscription):
    first = add_item(workspace, subscription, "one")
    second = add_item(workspace, subscription, "two")
    client.force_login(user)

    single = client.post(
        save_url(workspace, first), {"collection": collection.pk, "client_note": "x" * 2001}
    )
    bulk = client.post(
        bulk_url(workspace),
        {
            "action": "save",
            "collection": collection.pk,
            "ids": [second.pk],
            "client_note": "x" * 2001,
        },
    )

    assert single.status_code == bulk.status_code == 302
    assert not SavedArticle.objects.exists()
    shown = [str(message) for message in client.get(inbox_url(workspace)).context["messages"]]
    assert any("2000" in message for message in shown)


def test_inbox_note_at_the_limit_is_saved(client, user, workspace, collection, subscription):
    item = add_item(workspace, subscription, "one")
    client.force_login(user)

    client.post(save_url(workspace, item), {"collection": collection.pk, "client_note": "x" * 2000})

    assert len(SavedArticle.objects.get().client_note) == 2000


def test_revival_by_link_replaces_the_rule_and_matched_terms(collection, subscription, workspace):
    rule = AutoSaveRule.objects.create(workspace=workspace, name="Kernel", target=collection)
    article = add_item(workspace, subscription, "one").article
    saved, _ = items.save_article(
        collection, article, via="rule", rule=rule, matched_terms=["kernel"]
    )
    items.remove(saved)

    revived, created = items.save_article(collection, article, via="link")

    assert created
    revived.refresh_from_db()
    assert (revived.via, revived.rule, revived.matched_terms) == ("link", None, [])


def test_saving_an_existing_row_does_not_look_up_a_position(collection, subscription, workspace):
    article = add_item(workspace, subscription, "one").article
    items.save_article(collection, article, via="manual")

    with CaptureQueriesContext(connection) as queries:
        items.save_article(collection, article, via="manual")

    assert not [query for query in queries if "MAX(" in query["sql"].upper()]


def test_save_records_article_saved_event(workspace, collection, subscription):
    item = add_item(workspace, subscription, "one")

    saved, _ = items.save_article(collection, item.article, via="manual")

    event = Event.objects.get(kind="article.saved")
    assert event.workspace == workspace
    assert event.payload == {"collection_id": collection.pk, "saved_article_id": saved.pk}


def test_label_falls_back_to_link_host(workspace, subscription):
    item = add_item(workspace, subscription, "one")
    assert items.label_for(item) == "Wire"

    subscription.delete()
    item = InboxItem.objects.get(pk=item.pk)
    assert items.label_for(item) == "example.com"


def test_save_controls_hidden_while_switch_off(client, user, workspace, collection, subscription):
    item = add_item(workspace, subscription, "one")
    client.force_login(user)
    visible = client.get(inbox_url(workspace))
    assert 'name="collection"' in visible.content.decode()

    InstanceSettings.objects.update_or_create(pk=1, defaults={"collections_enabled": False})
    hidden = client.get(inbox_url(workspace))
    preview = client.get(reverse("inbox_preview", kwargs={"slug": workspace.slug, "pk": item.pk}))
    refused = client.post(save_url(workspace, item), {"collection": collection.pk})

    assert 'name="collection"' not in hidden.content.decode()
    assert 'name="saved"' not in hidden.content.decode()
    assert 'name="collection"' not in preview.content.decode()
    assert refused.status_code == 404


def test_member_role_can_save_into_workspace_collection(
    client, workspace, collection, subscription
):
    member = User.objects.create_user("carol")
    WorkspaceMember.objects.create(workspace=workspace, user=member, role="member")
    item = add_item(workspace, subscription, "one")
    client.force_login(member)

    response = client.post(save_url(workspace, item), {"collection": collection.pk})

    assert response.status_code == 302
    assert SavedArticle.objects.get().added_by == member
