import logging
from datetime import timedelta
from xml.etree import ElementTree

import pytest
from django.utils import timezone

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article, InboxItem
from rssphaser.core.logging import JsonFormatter
from rssphaser.core.models import InstanceSettings
from rssphaser.feeds import services
from rssphaser.feeds.models import FeedLink
from rssphaser.sources.models import Source, Subscription

NOW = timezone.now()


@pytest.fixture
def user(db):
    return User.objects.create_user("alice")


@pytest.fixture
def workspace(user):
    return user.personal_workspace


@pytest.fixture
def source(db):
    return Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)


@pytest.fixture
def subscription(workspace, source):
    return Subscription.objects.create(workspace=workspace, source=source, label="Vendor news")


def add_item(
    workspace, source, name, *, subscription=None, published_at=None, matched_at=None, **fields
):
    article = Article.objects.create(
        source=source,
        dedup_id=name,
        title=fields.pop("title", name),
        content_hash="b" * 64,
        published_at=published_at,
        **fields,
    )
    return InboxItem.objects.create(
        workspace=workspace,
        article=article,
        subscription=subscription,
        matched_at=matched_at or NOW,
    )


def feed_url(token):
    return f"/f/{token}/rss.xml"


def parse_feed(response):
    return ElementTree.fromstring(response.content)  # noqa: S314 - the feed is our own output


def parse_items(response):
    return parse_feed(response).findall("./channel/item")


def item_guids(response):
    return [item.findtext("guid") for item in parse_items(response)]


def test_token_stored_only_as_hash(user, workspace):
    link, token = services.create_feed_link(user, workspace, "Slack")
    assert token not in (link.token_hash, link.label)
    assert link.token_hash == services.hash_token(token)
    assert len(link.token_hash) == 64
    assert services.resolve(token) == link


def test_resolve_updates_last_used_at_at_most_hourly(user, workspace):
    link, token = services.create_feed_link(user, workspace, "Slack")
    services.resolve(token)
    link.refresh_from_db()
    first_use = link.last_used_at
    assert first_use is not None
    services.resolve(token)
    link.refresh_from_db()
    assert link.last_used_at == first_use
    FeedLink.objects.filter(pk=link.pk).update(last_used_at=first_use - timedelta(hours=2))
    services.resolve(token)
    link.refresh_from_db()
    assert link.last_used_at > first_use - timedelta(hours=1)


def test_revoked_link_is_404(client, user, workspace):
    link, token = services.create_feed_link(user, workspace, "Slack")
    assert client.get(feed_url(token)).status_code == 200
    services.revoke(link)
    assert client.get(feed_url(token)).status_code == 404


def test_unknown_token_is_404(client, db):
    assert client.get(feed_url("nope")).status_code == 404


def test_feed_lists_own_workspace_only(client, user, workspace, source):
    other = User.objects.create_user("bob").personal_workspace
    add_item(workspace, source, "mine")
    add_item(other, source, "theirs")
    _link, token = services.create_feed_link(user, workspace, "Slack")
    assert item_guids(client.get(feed_url(token))) == ["mine"]


def test_feed_caps_200_newest_first(client, user, workspace, source):
    for number in range(205):
        add_item(workspace, source, f"item-{number}", published_at=NOW - timedelta(minutes=number))
    _link, token = services.create_feed_link(user, workspace, "Slack")
    guids = item_guids(client.get(feed_url(token)))
    assert len(guids) == 200
    assert guids[0] == "item-0" and guids[-1] == "item-199"


def test_undated_items_sort_last(client, user, workspace, source):
    add_item(workspace, source, "undated", matched_at=NOW + timedelta(days=1))
    add_item(workspace, source, "old", published_at=NOW - timedelta(days=30))
    add_item(workspace, source, "new", published_at=NOW - timedelta(days=1))
    _link, token = services.create_feed_link(user, workspace, "Slack")
    assert item_guids(client.get(feed_url(token))) == ["new", "old", "undated"]


def test_items_of_one_poll_sort_newest_row_first(client, user, workspace, source):
    """Items matched together share their times; the newest row comes first on every database."""
    for name in ("first", "second", "third"):
        add_item(workspace, source, name, published_at=NOW, matched_at=NOW)
    _link, token = services.create_feed_link(user, workspace, "Slack")
    assert item_guids(client.get(feed_url(token))) == ["third", "second", "first"]


def test_guid_is_dedup_id(client, user, workspace, source, subscription):
    add_item(
        workspace, source, "abc123", subscription=subscription, author="Eve", html="<p>Body</p>"
    )
    _link, token = services.create_feed_link(user, workspace, "Slack")
    [item] = parse_items(client.get(feed_url(token)))
    guid = item.find("guid")
    assert guid.text == "abc123" and guid.get("isPermaLink") == "false"
    assert item.findtext("category") == "Vendor news"
    assert item.findtext("description") == "<p>Body</p>"
    assert item.findtext("{http://purl.org/dc/elements/1.1/}creator") == "Eve"


def test_item_without_link_has_no_link_element(client, user, workspace, source):
    add_item(workspace, source, "plain", link="")
    add_item(workspace, source, "unsafe", link="javascript:alert(1)")
    add_item(workspace, source, "linked", link="https://example.org/a")
    _link, token = services.create_feed_link(user, workspace, "Slack")
    items = {item.findtext("guid"): item for item in parse_items(client.get(feed_url(token)))}
    assert items["plain"].find("link") is None
    assert items["unsafe"].find("link") is None
    assert items["linked"].findtext("link") == "https://example.org/a"


def test_etag_304(client, user, workspace, source):
    add_item(workspace, source, "one")
    _link, token = services.create_feed_link(user, workspace, "Slack")
    first = client.get(feed_url(token))
    etag = first["ETag"]
    assert client.get(feed_url(token), HTTP_IF_NONE_MATCH=etag).status_code == 304
    assert client.get(feed_url(token), HTTP_IF_NONE_MATCH=f"W/{etag}").status_code == 304
    assert client.get(feed_url(token), HTTP_IF_NONE_MATCH='"other"').status_code == 200
    assert first["Last-Modified"]
    assert first["Content-Type"] == "application/rss+xml; charset=utf-8"


def test_etag_changes_after_new_match(client, user, workspace, source):
    add_item(workspace, source, "one")
    _link, token = services.create_feed_link(user, workspace, "Slack")
    before = client.get(feed_url(token))["ETag"]
    add_item(workspace, source, "two", matched_at=NOW + timedelta(minutes=1))
    after = client.get(feed_url(token), HTTP_IF_NONE_MATCH=before)
    assert after.status_code == 200 and after["ETag"] != before


def test_legacy_feed_serves_legacy_user(client, user, workspace, source):
    add_item(workspace, source, "legacy-item")
    settings_row = InstanceSettings.get()
    settings_row.legacy_feed_user = user
    settings_row.save()
    response = client.get("/feed.xml")
    assert response.status_code == 200
    assert item_guids(response) == ["legacy-item"]
    title = parse_feed(response).findtext("./channel/title")
    assert title == "RSSPhaser — Filtered Security Feed"


def test_legacy_feed_404_when_its_user_is_inactive(client, user, workspace, source):
    add_item(workspace, source, "legacy-item")
    settings_row = InstanceSettings.get()
    settings_row.legacy_feed_user = user
    settings_row.save()
    user.is_active = False
    user.save()
    assert client.get("/feed.xml").status_code == 404


def test_legacy_feed_404_when_unset(client, db):
    assert client.get("/feed.xml").status_code == 404


def test_referrer_policy_no_referrer(client, user, workspace):
    _link, token = services.create_feed_link(user, workspace, "Slack")
    response = client.get(feed_url(token))
    assert response["Referrer-Policy"] == "no-referrer"
    assert response["Cache-Control"] == "private, max-age=0"


def test_feeds_accept_get_and_head_only(client, user, workspace):
    _link, token = services.create_feed_link(user, workspace, "Slack")
    assert client.head(feed_url(token)).status_code == 200
    assert client.post(feed_url(token)).status_code == 405


def test_django_request_log_redacts_token(client, user, workspace, caplog):
    link, token = services.create_feed_link(user, workspace, "Slack")
    services.revoke(link)
    caplog.handler.setFormatter(JsonFormatter())  # the formatter the console handler uses
    with caplog.at_level(logging.WARNING, "django.request"):
        client.get(feed_url(token))
    assert caplog.records
    assert token not in caplog.text
    assert "/f/[redacted]/rss.xml" in caplog.text
