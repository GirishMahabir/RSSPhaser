from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

import pytest

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article, InboxItem
from rssphaser.core.hashing import sha256_hex
from rssphaser.core.models import AuditEntry, InstanceSettings
from rssphaser.feeds.builder import FEED_ITEM_CAP
from rssphaser.filtering.models import Keyword
from rssphaser.legacy_v1.importer import import_snapshot
from rssphaser.legacy_v1.reader import (
    V1KeywordRow,
    V1MatchRow,
    V1Snapshot,
    V1SourceRow,
    as_utc,
)
from rssphaser.sources import services
from rssphaser.sources.http import SafeHttpClient
from rssphaser.sources.models import Source, Subscription

# The importer takes a snapshot, so these tests need no v1 database.
pytestmark = pytest.mark.django_db

T0 = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)


@pytest.fixture
def admin(db):
    return User.objects.create_user("admin")


def source_row(id, *, url=None, name=None, enabled=True):
    return V1SourceRow(
        id=id,
        name=name or f"Source {id}",
        url=url or f"https://v1-{id}.example/feed",
        enabled=enabled,
        created_at=T0,
    )


def match_row(id, source_id, *, dedup_id=None, published_at=None, source_name="", **fields):
    values = {
        "title": f"Title {id}",
        "link": f"https://example.org/{id}",
        "body": f"<p>Body {id}</p>",
        "author": "Ann",
        "fetched_at": T0 + timedelta(minutes=id),
    }
    values.update(fields)
    return V1MatchRow(
        id=id,
        source_id=source_id,
        source_name=source_name,
        dedup_id=dedup_id or f"d{id}",
        published_at=published_at,
        **values,
    )


def snapshot(*, sources=(), keywords=(), matches=(), settings=None):
    return V1Snapshot(tuple(sources), tuple(keywords), tuple(matches), settings or {})


def keyword_row(id, term, *, mode="word", enabled=True):
    return V1KeywordRow(id=id, term=term, mode=mode, enabled=enabled)


def feed_items(client):
    response = client.get("/feed.xml")
    assert response.status_code == 200
    root = ElementTree.fromstring(response.content)  # noqa: S314 - the feed is our own output
    return root.findall("./channel/item")


def test_import_maps_sources_keywords_matches_settings(admin):
    data = snapshot(
        sources=[source_row(1, name="Alpha"), source_row(2, name="Beta", enabled=False)],
        keywords=[
            keyword_row(1, "ransomware"),
            keyword_row(2, "CVE-", mode="contains", enabled=False),
        ],
        matches=[match_row(1, 1, published_at=T0, body="<p>Hello <b>there</b></p>")],
        settings={
            "poll_interval_minutes": "30",
            "retention_max_matches": "1000",
            "retention_max_age_days": "60",
        },
    )

    report = import_snapshot(data, admin)

    workspace = admin.personal_workspace
    subscriptions = {s.label: s for s in Subscription.objects.filter(workspace=workspace)}
    assert set(subscriptions) == {"Alpha", "Beta"}
    assert subscriptions["Alpha"].enabled and not subscriptions["Beta"].enabled
    alpha = subscriptions["Alpha"].source
    assert alpha.kind == "rss" and alpha.config == {"url": "https://v1-1.example/feed"}
    assert alpha.next_poll_at is not None
    keywords = {k.term: k for k in Keyword.objects.filter(keyword_list=workspace.general_list)}
    assert (
        keywords["ransomware"].mode,
        keywords["ransomware"].kind,
        keywords["ransomware"].weight,
    ) == (
        "word",
        "include",
        1,
    )
    assert keywords["CVE-"].mode == "contains" and not keywords["CVE-"].enabled
    article = Article.objects.get()
    assert (article.source, article.dedup_id, article.title) == (alpha, "d1", "Title 1")
    assert article.text == "Hello there" and "<b>there</b>" in article.html
    assert article.published_at == T0 and article.fetched_at == T0 + timedelta(minutes=1)
    item = InboxItem.objects.get()
    assert (item.workspace, item.article, item.subscription) == (
        workspace,
        article,
        subscriptions["Alpha"],
    )
    assert (item.matched_terms, item.score, item.matched_at) == ([], 0, article.fetched_at)
    instance = InstanceSettings.get()
    assert (
        instance.poll_interval_minutes,
        instance.retention_inbox_max_items,
        instance.retention_inbox_days,
        instance.legacy_feed_user,
    ) == (30, 1000, 60, admin)
    assert report.settings_applied == (
        "poll_interval_minutes",
        "retention_inbox_max_items",
        "retention_inbox_days",
    )
    assert (report.sources_created, report.keywords_created, report.articles_created) == (2, 2, 1)
    assert (report.inbox_items_created, report.legacy_feed_user) == (1, "admin")
    entry = AuditEntry.objects.get(action="v1_imported")
    assert entry.detail["sources_created"] == 2 and entry.workspace == workspace


def test_import_twice_creates_nothing_new(admin):
    data = snapshot(
        sources=[source_row(1)],
        keywords=[keyword_row(1, "ransomware")],
        matches=[match_row(1, 1), match_row(2, 99)],
    )
    import_snapshot(data, admin)
    counts = [Source.objects.count(), Article.objects.count(), InboxItem.objects.count()]

    report = import_snapshot(data, admin)

    assert [Source.objects.count(), Article.objects.count(), InboxItem.objects.count()] == counts
    assert Keyword.objects.count() == 1
    assert (report.sources_created, report.sources_reused, report.placeholders_created) == (0, 1, 0)
    assert (report.keywords_created, report.keywords_skipped) == (0, 1)
    assert (report.articles_created, report.articles_skipped, report.inbox_items_created) == (
        0,
        2,
        0,
    )


def test_keyword_already_in_the_list_is_skipped_by_normalized_key(admin):
    import_snapshot(snapshot(keywords=[keyword_row(1, "Ransomware")]), admin)

    report = import_snapshot(snapshot(keywords=[keyword_row(2, "  ransomware ")]), admin)

    assert (report.keywords_created, report.keywords_skipped) == (0, 1)


def test_matches_of_deleted_sources_kept_on_disabled_placeholder(admin):
    data = snapshot(
        matches=[
            match_row(1, 7, source_name="Gone feed"),
            match_row(2, 7, source_name="Gone feed"),
            match_row(3, 8),
        ]
    )

    report = import_snapshot(data, admin)

    placeholder = Subscription.objects.get(label="Gone feed")
    assert not placeholder.enabled
    assert placeholder.source.fetch_key == sha256_hex("v1-archive:7")
    assert placeholder.source.config == {"url": ""}
    assert Subscription.objects.get(label="Deleted v1 source 8").source.fetch_key == sha256_hex(
        "v1-archive:8"
    )
    assert InboxItem.objects.filter(subscription=placeholder).count() == 2
    assert (report.placeholders_created, report.sources_created) == (2, 0)
    assert sorted(report.placeholder_labels) == ["Deleted v1 source 8", "Gone feed"]


def test_rejected_v1_url_becomes_placeholder(admin):
    data = snapshot(
        sources=[source_row(1, url="ftp://old.example/feed", name="Old FTP feed")],
        matches=[match_row(1, 1)],
    )

    report = import_snapshot(data, admin)

    placeholder = Subscription.objects.get(label="Old FTP feed")
    assert not placeholder.enabled and placeholder.source.config == {"url": ""}
    assert placeholder.source.fetch_key == sha256_hex("v1-archive:1")
    assert InboxItem.objects.get().subscription == placeholder
    assert (report.sources_created, report.placeholders_created) == (0, 1)
    assert report.placeholder_labels == ("Old FTP feed",)


def test_naive_v1_times_are_utc(admin, client):
    published = as_utc(datetime(2026, 3, 1, 10, 0))  # a naive v1 value, read as UTC
    data = snapshot(sources=[source_row(1)], matches=[match_row(1, 1, published_at=published)])

    import_snapshot(data, admin)

    (item,) = feed_items(client)
    assert parsedate_to_datetime(item.findtext("pubDate")) == datetime(
        2026, 3, 1, 10, 0, tzinfo=UTC
    )


def test_existing_subscription_reused(admin):
    workspace = admin.personal_workspace
    existing = services.subscribe(
        workspace, "rss", {"url": "https://v1-1.example/feed"}, label="Mine"
    )
    existing.enabled = False
    existing.save()
    source = existing.source
    source.etag = "keep"
    source.save()

    report = import_snapshot(snapshot(sources=[source_row(1, name="Alpha")]), admin)

    assert Subscription.objects.count() == 1 and Source.objects.count() == 1
    existing.refresh_from_db()
    assert (existing.label, existing.enabled) == ("Mine", False)
    assert (report.sources_created, report.sources_reused) == (0, 1)


def test_legacy_feed_serves_v1_dedup_ids(admin, client):
    count = FEED_ITEM_CAP + 5
    matches = [
        match_row(n, 1, dedup_id=f"https://v1/id/{n}", published_at=T0 + timedelta(hours=n))
        for n in range(1, count + 1)
    ]

    import_snapshot(snapshot(sources=[source_row(1)], matches=matches), admin)

    guids = [item.findtext("guid") for item in feed_items(client)]
    newest_first = [f"https://v1/id/{n}" for n in range(count, count - FEED_ITEM_CAP, -1)]
    assert guids == newest_first


def test_import_ignores_quotas_and_does_not_fetch(admin, monkeypatch):
    InstanceSettings.objects.update_or_create(
        pk=1, defaults={"quota_subscriptions_per_workspace": 1}
    )

    def refuse(*args, **kwargs):
        raise AssertionError("the import must not build an HTTP client")

    monkeypatch.setattr(SafeHttpClient, "__init__", refuse)
    data = snapshot(sources=[source_row(1), source_row(2), source_row(3)])

    report = import_snapshot(data, admin)

    assert report.sources_created == 3
    assert Subscription.objects.filter(workspace=admin.personal_workspace).count() == 3


def test_new_subscription_to_known_source_keeps_its_validators_without_fetch_now(admin):
    # The same address, already followed by someone else: the import must not reset the source.
    other = User.objects.create_user("other")
    services.subscribe(other.personal_workspace, "rss", {"url": "https://v1-1.example/feed"})
    Source.objects.update(etag="kept", next_poll_at=None)

    import_snapshot(snapshot(sources=[source_row(1)]), admin)

    source = Source.objects.get()
    assert (source.etag, source.next_poll_at) == ("kept", None)


@pytest.mark.parametrize(
    "app_state",
    [
        {"poll_interval_minutes": "0"},
        {"poll_interval_minutes": "soon"},
        {"retention_max_matches": "-5"},
        {"retention_max_age_days": ""},
    ],
)
def test_invalid_app_state_value_not_applied(admin, app_state):
    before = InstanceSettings.get()
    expected = (
        before.poll_interval_minutes,
        before.retention_inbox_max_items,
        before.retention_inbox_days,
    )

    report = import_snapshot(snapshot(settings=app_state), admin)

    after = InstanceSettings.get()
    assert (
        after.poll_interval_minutes,
        after.retention_inbox_max_items,
        after.retention_inbox_days,
    ) == expected
    assert report.settings_applied == ()
    assert after.legacy_feed_user == admin


def test_rejected_v1_url_without_matches_still_becomes_placeholder(admin):
    data = snapshot(sources=[source_row(1, url="ftp://old.example/feed", name="Old FTP feed")])

    report = import_snapshot(data, admin)

    placeholder = Subscription.objects.get(label="Old FTP feed")
    assert not placeholder.enabled
    assert placeholder.source.fetch_key == sha256_hex("v1-archive:1")
    assert (report.sources_created, report.placeholders_created) == (0, 1)


def test_placeholders_are_keyed_by_v1_id_not_url(admin):
    same_url = "ftp://old.example/feed"
    data = snapshot(
        sources=[
            source_row(1, url=same_url, name="First"),
            source_row(2, url=same_url, name="Second"),
        ],
        matches=[match_row(1, 1), match_row(2, 2)],
    )

    report = import_snapshot(data, admin)

    assert report.placeholders_created == 2
    first = Subscription.objects.get(label="First")
    second = Subscription.objects.get(label="Second")
    assert first.source != second.source
    assert [i.article.dedup_id for i in InboxItem.objects.filter(subscription=first)] == ["d1"]
    assert [i.article.dedup_id for i in InboxItem.objects.filter(subscription=second)] == ["d2"]


def test_invalid_v1_keyword_is_skipped_not_fatal(admin):
    data = snapshot(
        keywords=[
            keyword_row(1, "x" * 513),
            keyword_row(2, "---"),
            keyword_row(3, "fine"),
            keyword_row(4, "odd mode", mode="regex"),
        ]
    )

    report = import_snapshot(data, admin)

    terms = list(Keyword.objects.filter(keyword_list=admin.personal_workspace.general_list))
    assert [k.term for k in terms] == ["fine"]
    assert (report.keywords_created, report.keywords_skipped) == (1, 3)


def test_v1_retention_off_keeps_v2_defaults(admin):
    """v1 reads 0 as "off"; v2 has no such setting, so the import must not copy it."""
    report = import_snapshot(
        snapshot(settings={"retention_max_matches": "0", "retention_max_age_days": "0"}), admin
    )

    instance = InstanceSettings.get()
    assert (instance.retention_inbox_days, instance.retention_inbox_max_items) == (90, 5000)
    assert "retention_inbox_days" not in report.settings_applied
    assert "retention_inbox_max_items" not in report.settings_applied


def test_second_run_lists_no_placeholder_labels(admin):
    data = snapshot(matches=[match_row(1, 7, source_name="Gone feed")])
    import_snapshot(data, admin)

    report = import_snapshot(data, admin)

    assert (report.placeholders_created, report.placeholder_labels) == (0, ())
