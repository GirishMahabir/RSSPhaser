from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.articles.models import Article
from rssphaser.library import items
from rssphaser.library.models import UNDO_WINDOW, Collection, Comment, SavedArticle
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


@pytest.fixture
def source(db):
    return Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)


def make_article(source, name, link=None):
    return Article.objects.create(
        source=source,
        dedup_id=name,
        title=name,
        link=link if link is not None else f"https://example.com/{name}",
        content_hash="b" * 64,
        published_at=timezone.now(),
    )


def save(collection, source, name, **kwargs):
    article = make_article(source, name, kwargs.pop("link", None))
    saved, _ = items.save_article(collection, article, via="manual", source_label="Wire", **kwargs)
    return saved


def item_url(name, collection, saved, *extra, user=None):
    """A shared user reaches the collection through their own workspace's address."""
    slug = (user.personal_workspace if user else collection.workspace).slug
    return reverse(name, args=[slug, collection.pk, saved.pk, *extra])


def detail_url(collection, user=None):
    slug = (user.personal_workspace if user else collection.workspace).slug
    return reverse("collection_detail", args=[slug, collection.pk])


def member(workspace, username, role):
    user = User.objects.create_user(username)
    WorkspaceMember.objects.create(workspace=workspace, user=user, role=role)
    return user


def share(collection, username, role):
    user = User.objects.create_user(username)
    collection.shares.create(user=user, role=role)
    return user


def titles(collection):
    return [saved.article.title for saved in items.visible_items(collection)]


def test_note_edit_needs_editor(client, owner, workspace, collection, source):
    saved = save(collection, source, "one")
    viewer = share(collection, "vera", "viewer")
    client.force_login(viewer)
    viewer_url = item_url("item_note", collection, saved, user=viewer)
    assert client.post(viewer_url, {"client_note": "x"}).status_code == 404

    client.force_login(owner)
    response = client.post(item_url("item_note", collection, saved), {"client_note": "For Acme"})
    assert response.status_code == 302
    saved.refresh_from_db()
    assert saved.client_note == "For Acme"

    client.post(item_url("item_note", collection, saved), {"client_note": ""})
    saved.refresh_from_db()
    assert saved.client_note == ""


def test_note_longer_than_limit_is_refused(client, owner, collection, source):
    saved = save(collection, source, "one")
    client.force_login(owner)
    client.post(item_url("item_note", collection, saved), {"client_note": "x" * 2001})
    saved.refresh_from_db()
    assert saved.client_note == ""


def test_move_up_and_down_and_ends(client, owner, collection, source):
    first = save(collection, source, "first")
    second = save(collection, source, "second")
    third = save(collection, source, "third")
    client.force_login(owner)

    client.post(item_url("item_down", collection, first))
    assert titles(collection) == ["second", "first", "third"]
    client.post(item_url("item_up", collection, third))
    assert titles(collection) == ["second", "third", "first"]

    items.move_up(SavedArticle.objects.get(pk=second.pk))
    items.move_down(SavedArticle.objects.get(pk=first.pk))
    assert titles(collection) == ["second", "third", "first"]


def test_rows_sharing_a_position_can_be_reordered(collection, source):
    first = save(collection, source, "first")
    save(collection, source, "second")
    third = save(collection, source, "third")
    SavedArticle.objects.filter(collection=collection).update(position=5)

    items.move_up(SavedArticle.objects.get(pk=third.pk))

    assert titles(collection) == ["first", "third", "second"]
    positions = [row.position for row in items.visible_items(collection)]
    assert positions == [1, 2, 3]
    items.move_down(SavedArticle.objects.get(pk=first.pk))
    assert titles(collection) == ["third", "first", "second"]


def test_order_skips_removed_neighbour(collection, source):
    first = save(collection, source, "first")
    middle = save(collection, source, "middle")
    last = save(collection, source, "last")
    items.remove(middle)

    items.move_up(last)

    assert titles(collection) == ["last", "first"]
    assert (
        SavedArticle.objects.get(pk=first.pk).position
        != SavedArticle.objects.get(pk=last.pk).position
    )


def test_remove_then_undo_restores_position_and_comments(client, owner, collection, source):
    first = save(collection, source, "first")
    second = save(collection, source, "second")
    items.add_comment(first, owner, "keep me")
    client.force_login(owner)

    response = client.post(item_url("item_remove", collection, first))

    assert response.status_code == 302
    assert titles(collection) == ["second"]
    page = client.get(response["Location"])
    assert "first" in [str(m) for m in page.context["messages"]][0]
    assert item_url("item_undo", collection, first) in page.content.decode()

    client.post(item_url("item_undo", collection, first))
    assert titles(collection) == ["first", "second"]
    assert items.visible_items(collection)[0].comments.all()[0].text == "keep me"
    assert second.pk


def test_undo_after_window_refused(client, owner, collection, source):
    saved = save(collection, source, "one")
    items.remove(saved)
    SavedArticle.objects.filter(pk=saved.pk).update(
        removed_at=timezone.now() - UNDO_WINDOW - timedelta(minutes=1)
    )
    client.force_login(owner)

    response = client.post(item_url("item_undo", collection, saved), follow=True)

    assert SavedArticle.objects.get(pk=saved.pk).removed_at is not None
    assert [m.level_tag for m in response.context["messages"]] == ["error"]
    assert items.undo_remove(SavedArticle.objects.get(pk=saved.pk)) is False


def test_move_to_other_collection_needs_editor_on_both(
    client, owner, workspace, collection, source
):
    saved = save(collection, source, "one")
    own_target = Collection.objects.create(workspace=workspace, name="Archive")
    other_workspace = User.objects.create_user("bob").personal_workspace
    foreign = Collection.objects.create(workspace=other_workspace, name="Foreign")
    foreign.shares.create(user=owner, role="viewer")
    stranger_target = Collection.objects.create(workspace=other_workspace, name="Hidden")
    client.force_login(owner)
    move = item_url("item_move", collection, saved)

    assert client.post(move, {"target": foreign.pk}).status_code == 404
    assert client.post(move, {"target": stranger_target.pk}).status_code == 404
    assert client.post(move, {"target": collection.pk}).status_code == 404
    assert client.post(move, {"target": own_target.pk}).status_code == 302

    saved.refresh_from_db()
    assert saved.collection_id == own_target.pk
    assert saved.position == 1


def test_move_needs_editor_on_source(client, workspace, collection, source):
    saved = save(collection, source, "one")
    target = Collection.objects.create(workspace=workspace, name="Archive")
    viewer = share(collection, "vera", "viewer")
    target.shares.create(user=viewer, role="editor")
    client.force_login(viewer)
    move = item_url("item_move", collection, saved, user=viewer)
    assert client.post(move, {"target": target.pk}).status_code == 404


def test_move_when_target_already_has_article(owner, workspace, collection, source):
    saved = save(collection, source, "one")
    target = Collection.objects.create(workspace=workspace, name="Archive")
    twin, _ = items.save_article(target, saved.article, via="manual")
    items.remove(twin)
    items.add_comment(saved, owner, "stays")

    items.move_to(saved, target)

    twin.refresh_from_db()
    saved.refresh_from_db()
    assert twin.removed_at is None
    assert saved.removed_at is not None
    assert saved.collection_id == collection.pk
    assert titles(target) == ["one"]
    assert titles(collection) == []


def test_move_message_warns_when_the_copy_already_there_wins(
    client, owner, workspace, collection, source
):
    saved = save(collection, source, "one")
    target = Collection.objects.create(workspace=workspace, name="Archive")
    items.save_article(target, saved.article, via="manual")
    other = save(collection, source, "two")
    client.force_login(owner)

    onto_copy = client.post(item_url("item_move", collection, saved), {"target": target.pk})
    plain = client.post(item_url("item_move", collection, other), {"target": target.pk})
    shown = [str(message) for message in client.get(detail_url(collection)).context["messages"]]

    assert onto_copy.status_code == plain.status_code == 302
    assert len(shown) == 2
    assert "note and comments of this copy are removed" in shown[0]
    assert "removed" not in shown[1]


def test_move_to_empty_target_keeps_comments(owner, workspace, collection, source):
    saved = save(collection, source, "one")
    save(collection, source, "two")
    target = Collection.objects.create(workspace=workspace, name="Archive")
    save(target, source, "already")
    items.add_comment(saved, owner, "travels")

    items.move_to(saved, target)

    assert titles(target) == ["already", "one"]
    assert items.visible_items(target)[1].comments.all()[0].text == "travels"
    assert titles(collection) == ["two"]


def test_comments_add_and_delete_rights(client, owner, workspace, collection, source):
    saved = save(collection, source, "one")
    editor = member(workspace, "erin", "member")
    other_editor = member(workspace, "eve", "member")
    viewer = share(collection, "vera", "viewer")

    client.force_login(viewer)
    viewer_post = item_url("comment_add", collection, saved, user=viewer)
    assert client.post(viewer_post, {"text": "hi"}).status_code == 404

    client.force_login(editor)
    response = client.post(item_url("comment_add", collection, saved), {"text": "Internal"})
    assert response.status_code == 302
    comment = Comment.objects.get()
    assert comment.author_label == "erin"
    assert comment.author == editor

    client.post(item_url("comment_add", collection, saved), {"text": "x" * 2001})
    client.post(item_url("comment_add", collection, saved), {"text": "   "})
    assert Comment.objects.count() == 1

    delete = item_url("comment_delete", collection, saved, comment.pk)
    client.force_login(other_editor)
    assert client.post(delete).status_code == 404
    client.force_login(viewer)
    viewer_delete = item_url("comment_delete", collection, saved, comment.pk, user=viewer)
    assert client.post(viewer_delete).status_code == 404
    assert Comment.objects.count() == 1

    client.force_login(editor)
    assert client.post(delete).status_code == 302
    assert Comment.objects.count() == 0

    comment = items.add_comment(saved, editor, "again")
    client.force_login(owner)
    assert client.post(item_url("comment_delete", collection, saved, comment.pk)).status_code == 302
    assert Comment.objects.count() == 0


def test_item_of_another_collection_is_404(client, owner, workspace, collection, source):
    other = Collection.objects.create(workspace=workspace, name="Other")
    saved = save(other, source, "one")
    client.force_login(owner)
    url = reverse("item_note", args=[workspace.slug, collection.pk, saved.pk])
    assert client.post(url, {"client_note": "x"}).status_code == 404


def test_viewer_sees_no_controls_and_gets_404_on_posts(client, owner, collection, source):
    saved = save(collection, source, "one", client_note="Patch today")
    items.add_comment(saved, owner, "Team talk")
    viewer = share(collection, "vera", "viewer")
    client.force_login(viewer)

    response = client.get(detail_url(collection, viewer))
    body = response.content.decode()

    assert response.status_code == 200
    assert "Client note (may go in digests)" in body
    assert "Patch today" in body
    assert "Internal comment (never emailed)" in body
    for name in ("item_note", "item_up", "item_down", "item_remove", "item_move", "comment_add"):
        assert item_url(name, collection, saved, user=viewer) not in body
        assert client.post(item_url(name, collection, saved, user=viewer)).status_code == 404


def test_editor_sees_controls(client, owner, collection, source):
    saved = save(collection, source, "one")
    Collection.objects.create(workspace=collection.workspace, name="Archive")
    client.force_login(owner)

    body = client.get(detail_url(collection)).content.decode()

    assert item_url("item_remove", collection, saved) in body
    assert 'aria-label="Move up: one"' in body
    assert "Archive" in body


def test_javascript_link_never_rendered(client, owner, collection, source):
    save(collection, source, "bad", link="javascript:alert(1)")
    save(collection, source, "good", link="https://example.com/good")
    client.force_login(owner)

    body = client.get(detail_url(collection)).content.decode()

    assert "javascript:" not in body
    assert 'href="https://example.com/good"' in body


def count_queries(client, collection):
    with CaptureQueriesContext(connection) as queries:
        response = client.get(detail_url(collection))
    assert response.status_code == 200
    return len(queries)


def test_items_page_query_count_is_constant(client, owner, workspace, collection, source):
    Collection.objects.create(workspace=workspace, name="Archive")
    first = save(collection, source, "one")
    items.add_comment(first, owner, "c")
    client.force_login(owner)
    client.get(detail_url(collection))  # warm caches that load once per process
    one_item = count_queries(client, collection)

    for number in range(4):
        saved = save(collection, source, f"more{number}")
        items.add_comment(saved, owner, "a")
        items.add_comment(saved, owner, "b")

    assert count_queries(client, collection) == one_item


@pytest.mark.parametrize("change", ["revoked", "downgraded"])
def test_share_holder_who_loses_edit_rights_changes_nothing(
    client, owner, collection, source, change
):
    saved = save(collection, source, "one")
    holder = share(collection, "hank", "editor")
    client.force_login(holder)
    row = holder.collection_shares.get()
    if change == "revoked":
        row.delete()
    else:
        row.role = "viewer"
        row.save()

    removed = client.post(item_url("item_remove", collection, saved, user=holder))
    commented = client.post(
        item_url("comment_add", collection, saved, user=holder), {"text": "Still here?"}
    )

    assert removed.status_code == commented.status_code == 404
    saved.refresh_from_db()
    assert saved.removed_at is None
    assert not Comment.objects.exists()
