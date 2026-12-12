import logging

import pytest
from django.db import IntegrityError, transaction
from django.test import RequestFactory

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.articles.models import Article
from rssphaser.core.logging import JsonFormatter
from rssphaser.core.models import AuditEntry, InstanceSettings
from rssphaser.feeds import services
from rssphaser.feeds.models import FeedLink
from rssphaser.feeds.tests.test_feeds import feed_url, item_guids, parse_items
from rssphaser.library import items, sharing
from rssphaser.library.models import Collection
from rssphaser.sources.models import Source


@pytest.fixture(autouse=True)
def collections_on(db):
    InstanceSettings.objects.update_or_create(pk=1, defaults={"collections_enabled": True})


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
def source(db):
    return Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)


@pytest.fixture
def link_and_token(user, collection):
    return services.create_collection_feed_link(user, collection, "Partner")


def save(collection, source, name, **fields):
    link = fields.pop("link", f"https://example.com/{name}")
    article = Article.objects.create(
        source=source,
        dedup_id=name,
        title=name,
        link=link,
        html="<p>UPSTREAM BODY</p>",
        content_hash="b" * 64,
    )
    saved, _created = items.save_article(
        collection, article, via="manual", source_label="Wire", **fields
    )
    return saved


def test_collection_feed_lists_live_items_with_notes_only(
    client, user, collection, source, link_and_token
):
    _link, token = link_and_token
    kept = save(collection, source, "kept", client_note="Read <b>this</b> first")
    removed = save(collection, source, "gone")
    unsafe = save(collection, source, "unsafe", link="javascript:alert(1)")
    items.remove(removed)
    items.add_comment(kept, user, "INTERNAL REMARK")

    response = client.get(feed_url(token))

    body = response.content.decode()
    assert response.status_code == 200
    assert "UPSTREAM BODY" not in body
    assert "INTERNAL REMARK" not in body
    assert "javascript:" not in body
    assert f"rssphaser-saved-{kept.pk}" in item_guids(response)
    assert f"rssphaser-saved-{removed.pk}" not in item_guids(response)
    assert f"rssphaser-saved-{unsafe.pk}" in item_guids(response)
    assert "&lt;b&gt;this&lt;/b&gt; first" in body
    assert "<title>RSSPhaser: Reading</title>" in body
    first = [item for item in parse_items(response) if item.findtext("title") == "kept"][0]
    assert first.findtext("category") == "Wire"


def test_collection_feed_conditional_get_answers_304(client, collection, source, link_and_token):
    _link, token = link_and_token
    save(collection, source, "one")
    first = client.get(feed_url(token))

    again = client.get(feed_url(token), HTTP_IF_NONE_MATCH=first["ETag"])

    assert again.status_code == 304
    save(collection, source, "two")
    changed = client.get(feed_url(token), HTTP_IF_NONE_MATCH=first["ETag"])
    assert changed.status_code == 200
    assert changed["ETag"] != first["ETag"]


def test_note_edit_alone_keeps_the_etag_until_the_next_add_or_remove(
    client, collection, source, link_and_token
):
    """Accepted and documented: a client-note edit does not change the ETag."""
    _link, token = link_and_token
    saved = save(collection, source, "one")
    first = client.get(feed_url(token))

    saved.client_note = "edited"
    saved.save(update_fields=["client_note"])

    assert client.get(feed_url(token))["ETag"] == first["ETag"]


def test_renaming_the_collection_changes_the_etag(client, collection, source, link_and_token):
    _link, token = link_and_token
    save(collection, source, "one")
    first = client.get(feed_url(token))

    collection.name = "Renamed"
    collection.save(update_fields=["name"])

    changed = client.get(feed_url(token), HTTP_IF_NONE_MATCH=first["ETag"])
    assert changed.status_code == 200
    assert changed["ETag"] != first["ETag"]
    assert "RSSPhaser: Renamed" in changed.content.decode()


def test_removing_one_article_and_undoing_another_changes_the_etag(
    client, collection, source, link_and_token
):
    """The live count and newest add time are the same before and after; only removed_at moves."""
    _link, token = link_and_token
    first_saved = save(collection, source, "one")
    second_saved = save(collection, source, "two")
    save(collection, source, "newest")
    items.remove(first_saved)
    before = client.get(feed_url(token))

    items.remove(second_saved)
    assert items.undo_remove(first_saved)

    after = client.get(feed_url(token), HTTP_IF_NONE_MATCH=before["ETag"])
    assert after.status_code == 200
    assert after["ETag"] != before["ETag"]


def test_collection_feed_headers_match_inbox_feed(client, user, workspace, link_and_token):
    _link, token = link_and_token
    _inbox_link, inbox_token = services.create_feed_link(user, workspace, "Inbox")

    collection_response = client.get(feed_url(token))
    inbox_response = client.get(feed_url(inbox_token))

    for name in ("Referrer-Policy", "Cache-Control", "Content-Type"):
        assert collection_response[name] == inbox_response[name]


def test_collection_link_stops_when_creator_loses_ownership(
    client, user, workspace, link_and_token
):
    _link, token = link_and_token
    other = User.objects.create_user("carol")
    WorkspaceMember.objects.create(workspace=workspace, user=other, role="owner")
    WorkspaceMember.objects.filter(workspace=workspace, user=user).update(role="member")

    assert client.get(feed_url(token)).status_code == 404


def test_collection_link_stops_when_collections_switched_off(client, link_and_token):
    _link, token = link_and_token
    InstanceSettings.objects.update_or_create(pk=1, defaults={"collections_enabled": False})

    assert client.get(feed_url(token)).status_code == 404


def test_collection_link_stops_when_workspace_differs(client, user, collection, link_and_token):
    _link, token = link_and_token
    other = User.objects.create_user("dave")
    Collection.objects.filter(pk=collection.pk).update(workspace=other.personal_workspace)

    assert client.get(feed_url(token)).status_code == 404


def request_of(user):
    request = RequestFactory().post("/")
    request.user = user
    return request


def test_transfer_revokes_collection_links(client, user, collection, link_and_token):
    link, token = link_and_token
    bob = User.objects.create_user("bob")
    collection.shares.create(user=bob, role="editor")

    sharing.transfer(collection, bob, request=request_of(user))

    link.refresh_from_db()
    assert link.revoked_at is not None
    assert client.get(feed_url(token)).status_code == 404


def test_deleting_collection_removes_its_links(client, collection, link_and_token):
    from rssphaser.library import services as library_services

    _link, token = link_and_token

    library_services.delete_collection(collection)

    assert not FeedLink.objects.exists()
    assert client.get(feed_url(token)).status_code == 404


def test_scope_constraint(user, workspace, collection):
    def make(scope, target):
        with transaction.atomic():
            FeedLink.objects.create(
                user=user,
                workspace=workspace,
                label="x",
                token_hash=f"{scope}{target}".ljust(64, "0"),
                scope=scope,
                collection=target,
            )

    make("inbox", None)
    make("collection", collection)
    with pytest.raises(IntegrityError):
        make("inbox", collection)
    with pytest.raises(IntegrityError):
        make("collection", None)


def test_collection_links_count_toward_the_feed_link_quota(user, workspace, collection):
    InstanceSettings.objects.filter(pk=1).update(quota_feed_links_per_user=1)
    services.create_feed_link(user, workspace, "Inbox")

    with pytest.raises(Exception, match="feed links"):
        services.create_collection_feed_link(user, collection, "Partner")


def test_creating_and_revoking_audit_only_ids(user, collection):
    link, token = services.create_collection_feed_link(user, collection, "Secret label")

    services.revoke(link)

    entries = AuditEntry.objects.filter(action__startswith="feed_link")
    assert entries.count() == 2
    for entry in entries:
        assert entry.target == f"feed_link:{link.pk}"
        assert entry.detail == {"collection": collection.pk}
        assert token not in str(entry.detail)
        assert "Secret label" not in entry.target
        assert "Reading" not in entry.target


def test_token_redacted_in_access_log(client, link_and_token, caplog):
    link, token = link_and_token
    services.revoke(link)
    caplog.handler.setFormatter(JsonFormatter())
    with caplog.at_level(logging.WARNING, "django.request"):
        client.get(feed_url(token))
    assert caplog.records
    assert token not in caplog.text
    assert "/f/[redacted]/rss.xml" in caplog.text
