import random
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from django import forms

from rssphaser.accounts.models import User
from rssphaser.articles.models import (
    EXCERPT_MAX_LENGTH,
    Article,
    InboxItem,
    RecentItem,
    VulnerabilityInfo,
)
from rssphaser.articles.vulnerabilities import MAX_KEV_REMOVALS_PER_POLL, replace_kev_catalog
from rssphaser.core.hashing import sha256_hex
from rssphaser.core.models import Event, InstanceSettings
from rssphaser.filtering.models import Keyword
from rssphaser.sources import adapters, pipeline, retention, services
from rssphaser.sources.adapters import register_adapter
from rssphaser.sources.adapters.base import (
    FetchResult,
    KevFact,
    NormalizedItem,
    SeverityFact,
    SourceAdapter,
)
from rssphaser.sources.content import content_hash
from rssphaser.sources.errors import BlockedAddressError
from rssphaser.sources.models import Source, Subscription
from rssphaser.sources.pipeline import poll_source

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
FEED_URL = "https://example.com/feed"


class ScriptedAdapter(SourceAdapter):
    """Fetches through the given client, then returns ``result`` (or raises it)."""

    kind = "scripted"
    label = "Scripted"
    minimum_interval_minutes = 5

    def __init__(self):
        self.result = FetchResult("ok")

    def config_form_class(self):
        return forms.Form

    def canonical_config(self, raw):
        return raw

    def display_url(self, config):
        return config["url"]

    def fetch(self, source, http):
        http.get(source.config["url"])
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeHttp:
    def get(self, url, **kwargs):
        return None


class BlockingHttp:
    def get(self, url, **kwargs):
        raise BlockedAddressError("example.com: resolves to a private address")


class ZeroJitter:
    def uniform(self, low, high):
        return 0.0


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.setattr(adapters, "_registry", {})
    monkeypatch.setattr(adapters, "_entry_points_loaded", True)
    scripted = ScriptedAdapter()
    register_adapter(scripted)
    return scripted


@pytest.fixture
def source(db):
    return Source.objects.create(
        kind="scripted", config={"url": FEED_URL}, fetch_key="a" * 64, next_poll_at=NOW
    )


@pytest.fixture
def alice(db):
    return User.objects.create_user("alice").personal_workspace


@pytest.fixture
def bob(db):
    return User.objects.create_user("bob").personal_workspace


def subscribe(workspace, source, terms=(), **flags):
    for term in terms:
        Keyword.objects.create(keyword_list=workspace.general_list, term=term)
    return Subscription.objects.create(workspace=workspace, source=source, label="Feed", **flags)


def make_item(number, title="Linux kernel flaw", text="A bug in the kernel.", **fields):
    defaults = {
        "dedup_id": f"id-{number}",
        "title": title,
        "link": f"https://example.com/{number}",
        "html": f"<p>{text}</p>",
        "text": text,
    }
    return NormalizedItem(**(defaults | fields))


def poll(source, *, now=NOW, http=None, rng=None):
    rng = rng or random.Random(0)  # noqa: S311 - a fixed seed, for repeatable tests
    return poll_source(source.pk, http=http or FakeHttp(), now=now, rng=rng)


def subscription_backfilled_at(subscription):
    return Subscription.objects.get(pk=subscription.pk).backfilled_at


def inbox_dedup_ids(workspace):
    """The workspace's inbox dedup ids, sorted in Python so no database collation applies."""
    items = InboxItem.objects.filter(workspace=workspace).select_related("article")
    return sorted(item.article.dedup_id for item in items)


def test_two_workspaces_same_source_get_their_own_matches(adapter, source, alice, bob):
    alice_subscription = subscribe(alice, source, ["linux"])
    subscribe(bob, source, ["windows"])
    adapter.result = FetchResult(
        "ok",
        items=[
            make_item(1, title="Linux kernel flaw"),
            make_item(2, title="Windows update", text="Patch Tuesday."),
            make_item(3, title="Cooking", text="Soup."),
        ],
    )
    outcome = poll(source)
    assert (outcome.status, outcome.new_articles, outcome.new_inbox_items) == ("ok", 2, 2)
    assert inbox_dedup_ids(alice) == ["id-1"]
    assert inbox_dedup_ids(bob) == ["id-2"]
    alice_item = InboxItem.objects.get(workspace=alice)
    assert alice_item.matched_terms == ["linux"]
    assert alice_item.score == 1
    assert alice_item.subscription == alice_subscription
    assert alice_item.matched_at == NOW
    assert Article.objects.count() == 2
    assert RecentItem.objects.count() == 3


def test_keep_all_items_takes_everything(adapter, source, alice):
    subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult("ok", items=[make_item(1), make_item(2, title="Cooking")])
    outcome = poll(source)
    assert outcome.new_inbox_items == 2
    assert inbox_dedup_ids(alice) == ["id-1", "id-2"]


def test_no_include_terms_matches_nothing(adapter, source, alice):
    subscribe(alice, source)
    adapter.result = FetchResult("ok", items=[make_item(1)])
    outcome = poll(source)
    assert (outcome.status, outcome.new_articles, outcome.new_inbox_items) == ("ok", 0, 0)
    assert not Article.objects.exists()
    assert RecentItem.objects.count() == 1


def test_disabled_subscription_gets_nothing(adapter, source, alice):
    subscribe(alice, source, keep_all_items=True, enabled=False)
    adapter.result = FetchResult("ok", items=[make_item(1)])
    assert poll(source).new_inbox_items == 0


def test_inactive_owner_gets_nothing(adapter, source, alice, bob):
    subscribe(alice, source, keep_all_items=True)
    subscribe(bob, source, keep_all_items=True)
    User.objects.filter(username="alice").update(is_active=False)
    adapter.result = FetchResult("ok", items=[make_item(1)])
    outcome = poll(source)
    assert outcome.new_inbox_items == 1
    assert inbox_dedup_ids(alice) == []
    assert inbox_dedup_ids(bob) == ["id-1"]


def test_article_fields_come_from_the_item(adapter, source, alice):
    subscribe(alice, source, keep_all_items=True)
    published = NOW - timedelta(hours=1)
    item = make_item(
        1,
        link="https://Example.com/a?utm_source=x&b=1",
        author="Ann",
        published=published,
        identifiers=("CVE-2026-1234",),
        extra={"withdrawn": True, "severity": "high"},
    )
    adapter.result = FetchResult("ok", items=[item])
    poll(source)
    article = Article.objects.get()
    assert article.canonical_url == "https://example.com/a?b=1"
    assert article.canonical_url_hash == sha256_hex("https://example.com/a?b=1")
    assert article.content_hash == content_hash(item.title, item.link, item.text)
    assert article.identifiers == ["CVE-2026-1234"]
    assert (article.html, article.text, article.author) == (item.html, item.text, "Ann")
    assert (article.published_at, article.fetched_at, article.updated_at) == (published, NOW, None)
    assert article.withdrawn is True
    assert article.extra == {"withdrawn": True, "severity": "high"}


def test_changed_content_updates_article(adapter, source, alice):
    subscribe(alice, source, ["linux"])
    adapter.result = FetchResult("ok", items=[make_item(1, text="First version.")])
    poll(source)
    later = NOW + timedelta(hours=1)
    poll(source, now=later)
    assert Article.objects.get().updated_at is None  # same content, nothing to update

    adapter.result = FetchResult("ok", items=[make_item(1, text="Patched version.")])
    much_later = NOW + timedelta(hours=2)
    outcome = poll(source, now=much_later)
    article = Article.objects.get()
    assert article.text == "Patched version."
    assert article.updated_at == much_later
    assert (outcome.new_articles, outcome.new_inbox_items) == (0, 0)
    assert InboxItem.objects.count() == 1


def test_withdrawn_advisory_with_unchanged_text_is_updated(adapter, source, alice):
    subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult("ok", items=[make_item(1, extra={"withdrawn": False})])
    poll(source)
    adapter.result = FetchResult("ok", items=[make_item(1, extra={"withdrawn": True})])
    later = NOW + timedelta(hours=1)
    poll(source, now=later)
    article = Article.objects.get()
    assert article.withdrawn is True
    assert article.extra == {"withdrawn": True}
    assert article.updated_at == later


def test_changed_extra_alone_updates_article(adapter, source, alice):
    subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult("ok", items=[make_item(1, extra={"severity": "low"})])
    poll(source)
    adapter.result = FetchResult("ok", items=[make_item(1, extra={"severity": "high"})])
    later = NOW + timedelta(hours=1)
    poll(source, now=later)
    article = Article.objects.get()
    assert (article.extra, article.updated_at) == ({"severity": "high"}, later)


def test_ok_result_stores_validators_and_cursor(adapter, source, alice):
    Source.objects.filter(pk=source.pk).update(cursor={"kept": 1}, consecutive_failures=2)
    state = {"etag": '"v2"', "last_modified": "Tue, 01 Dec 2026", "updated_since": "2026-12-05"}
    adapter.result = FetchResult("ok", state=state)
    poll(source)
    source.refresh_from_db()
    assert (source.etag, source.last_modified) == ('"v2"', "Tue, 01 Dec 2026")
    assert source.cursor == {"kept": 1, "updated_since": "2026-12-05"}
    assert (source.last_status, source.consecutive_failures, source.last_error) == ("ok", 0, "")
    assert source.last_polled_at == NOW
    assert source.last_duration_ms is not None


def test_not_modified_keeps_state_and_schedules_next(adapter, source):
    Source.objects.filter(pk=source.pk).update(
        etag='"v1"', last_modified="Mon", cursor={"page": 2}, consecutive_failures=2
    )
    adapter.result = FetchResult("not_modified")
    outcome = poll(source, rng=ZeroJitter())
    source.refresh_from_db()
    assert outcome.status == "not_modified"
    assert (source.etag, source.last_modified, source.cursor) == ('"v1"', "Mon", {"page": 2})
    assert (source.last_status, source.consecutive_failures) == ("not_modified", 0)
    assert source.next_poll_at == NOW + timedelta(minutes=15)


def test_blocked_source_records_error_and_backs_off(adapter, source):
    Source.objects.filter(pk=source.pk).update(interval_minutes=15)
    outcome = poll(source, http=BlockingHttp(), rng=ZeroJitter())
    source.refresh_from_db()
    message = "example.com: resolves to a private address"
    assert (outcome.status, outcome.error) == ("error", message)
    assert (source.last_status, source.last_error) == ("error", message)
    assert source.consecutive_failures == 1
    assert source.next_poll_at == NOW + timedelta(minutes=30)


def test_error_result_honours_a_longer_retry_after(adapter, source):
    adapter.result = FetchResult("error", error="HTTP 429", retry_after_seconds=3600)
    outcome = poll(source, rng=ZeroJitter())
    source.refresh_from_db()
    assert (outcome.status, outcome.error) == ("error", "HTTP 429")
    assert source.next_poll_at == NOW + timedelta(minutes=60)


def test_adapter_crash_is_recorded_as_an_internal_error(adapter, source, caplog):
    adapter.result = RuntimeError("token=secret")
    outcome = poll(source, rng=ZeroJitter())
    source.refresh_from_db()
    assert (outcome.status, outcome.error) == ("error", "internal error")
    assert (source.last_error, source.consecutive_failures) == ("internal error", 1)
    assert source.next_poll_at == NOW + timedelta(minutes=30)
    assert caplog.records[-1].exc_info is not None  # the traceback is logged, not stored


def test_flood_guard_caps_new_inbox_items(adapter, source, alice):
    InstanceSettings.objects.update_or_create(pk=1, defaults={"flood_guard_per_poll": 3})
    subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult("ok", items=[make_item(n) for n in range(5)])
    outcome = poll(source)
    source.refresh_from_db()
    assert (outcome.new_inbox_items, outcome.skipped_by_flood_guard) == (3, 2)
    assert source.skipped_by_flood_guard == 2
    assert inbox_dedup_ids(alice) == ["id-0", "id-1", "id-2"]
    assert Article.objects.count() == 3


def test_event_recorded_per_workspace(adapter, source, alice, bob):
    subscribe(alice, source, keep_all_items=True)
    subscribe(bob, source, ["linux"])
    adapter.result = FetchResult("ok", items=[make_item(1), make_item(2, title="Cooking")])
    poll(source)
    for workspace in (alice, bob):
        event = Event.objects.get(kind="article.matched", workspace=workspace)
        item_ids = sorted(
            InboxItem.objects.filter(workspace=workspace).values_list("pk", flat=True)
        )
        assert event.payload == {"inbox_item_ids": item_ids, "source_id": source.pk}

    poll(source, now=NOW + timedelta(hours=1))
    assert Event.objects.count() == 2  # nothing new, no new events


def test_oversized_fields_are_bounded(adapter, source, alice):
    subscribe(alice, source, keep_all_items=True)
    long_link = "https://example.com/" + "a" * 2048
    adapter.result = FetchResult(
        "ok",
        items=[
            make_item(1, title="T" * 2000, author="A" * 300, link=long_link),
            make_item(2, dedup_id="x" * 256),
        ],
        state={"etag": "e" * 513},
    )
    outcome = poll(source)
    source.refresh_from_db()
    article = Article.objects.get()
    assert (len(article.title), len(article.author)) == (1024, 255)
    assert (article.link, article.canonical_url, article.canonical_url_hash) == ("", "", "")
    assert RecentItem.objects.get().link == ""
    assert outcome.status == "ok"
    assert "1 item skipped" in outcome.error
    assert source.last_error == outcome.error
    assert source.etag == ""


def test_items_the_adapter_could_not_read_are_reported(adapter, source, alice):
    subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult(
        "ok", items=[make_item(1), make_item(2, dedup_id="x" * 256)], skipped_items=2
    )
    outcome = poll(source)
    assert outcome.status == "ok"
    assert outcome.new_inbox_items == 1
    assert outcome.error == (
        "2 items skipped: not readable; 1 item skipped: identifier longer than 255 characters"
    )


def test_recent_items_are_upserted_with_a_bounded_excerpt(adapter, source):
    adapter.result = FetchResult("ok", items=[make_item(1, text="x" * (EXCERPT_MAX_LENGTH + 1))])
    poll(source)
    first = RecentItem.objects.get()
    assert len(first.excerpt) == EXCERPT_MAX_LENGTH

    later = NOW + timedelta(hours=1)
    adapter.result = FetchResult("ok", items=[make_item(1, title="Renamed")])
    poll(source, now=later)
    recent = RecentItem.objects.get()
    assert recent.pk == first.pk  # updated in place
    assert (recent.title, recent.fetched_at) == ("Renamed", later)
    assert recent.excerpt == "A bug in the kernel."


def test_repeated_item_in_one_fetch_is_stored_once(adapter, source, alice):
    subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult("ok", items=[make_item(1), make_item(1)])
    outcome = poll(source)
    assert (outcome.new_articles, outcome.new_inbox_items) == (1, 1)
    assert RecentItem.objects.count() == 1


def test_two_workspaces_matching_one_item_share_one_article(adapter, source, alice, bob):
    subscribe(alice, source, ["linux"])
    subscribe(bob, source, ["kernel"])
    adapter.result = FetchResult("ok", items=[make_item(1)])
    outcome = poll(source)
    article = Article.objects.get()
    assert (outcome.new_articles, outcome.new_inbox_items) == (1, 2)
    assert set(article.inbox_items.values_list("workspace", flat=True)) == {alice.pk, bob.pk}


def test_late_subscriber_receives_an_existing_article(adapter, source, alice, bob):
    subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult("ok", items=[make_item(1)])
    poll(source)
    subscribe(bob, source, keep_all_items=True)
    outcome = poll(source, now=NOW + timedelta(hours=1))
    assert (outcome.new_articles, outcome.new_inbox_items) == (0, 1)
    assert Article.objects.count() == 1
    assert inbox_dedup_ids(bob) == ["id-1"]


def test_pruned_match_still_in_the_feed_is_not_filed_again(adapter, source, alice):
    subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult("ok", items=[make_item(1)])
    poll(source)
    poll(source, now=NOW + timedelta(days=90))  # the entry is still in the feed
    retention.prune(now=NOW + timedelta(days=91))
    assert not InboxItem.objects.exists()

    outcome = poll(source, now=NOW + timedelta(days=91))
    assert (outcome.new_articles, outcome.new_inbox_items) == (0, 0)
    assert not InboxItem.objects.exists()
    assert not Event.objects.exists()  # the first match's event was pruned; no new one


def test_pruned_match_of_an_unchanged_feed_is_not_filed_again(adapter, source, alice):
    """A quiet feed answers 304 for months; its items are still upstream all that time."""
    subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult("ok", items=[make_item(1)])
    poll(source)
    adapter.result = FetchResult("not_modified")
    poll(source, now=NOW + timedelta(days=90))
    retention.prune(now=NOW + timedelta(days=91))

    adapter.result = FetchResult("ok", items=[make_item(1), make_item(2)])
    outcome = poll(source, now=NOW + timedelta(days=91))
    assert inbox_dedup_ids(alice) == ["id-2"]
    assert outcome.new_inbox_items == 1


def test_not_modified_keeps_only_the_last_fetched_items_fresh(adapter, source):
    adapter.result = FetchResult("ok", items=[make_item(1), make_item(2)])
    poll(source)
    adapter.result = FetchResult("ok", items=[make_item(2)])  # item 1 left the feed
    poll(source, now=NOW + timedelta(hours=1))
    adapter.result = FetchResult("not_modified")
    later = NOW + timedelta(hours=2)
    poll(source, now=later)
    fetched = dict(RecentItem.objects.values_list("dedup_id", "fetched_at"))
    assert fetched == {"id-1": NOW, "id-2": later}


def test_existing_article_is_filed_only_in_a_subscription_backfill(adapter, source, alice):
    subscription = subscribe(alice, source, ["linux"])
    adapter.result = FetchResult("ok", items=[make_item(1), make_item(2, title="Cooking")])
    poll(source)
    assert subscription_backfilled_at(subscription) == NOW
    Keyword.objects.create(keyword_list=alice.general_list, term="cooking")
    Article.objects.create(source=source, dedup_id="id-2", title="Cooking", content_hash="c")

    poll(source, now=NOW + timedelta(hours=1))
    assert inbox_dedup_ids(alice) == ["id-1"]  # id-2 exists already and was not filed


def test_new_subscriber_to_a_polled_source_gets_its_existing_matches(adapter, alice, bob):
    for workspace in (alice, bob):
        Keyword.objects.create(keyword_list=workspace.general_list, term="linux")
    first = services.subscribe(alice, "scripted", {"url": FEED_URL})
    items = [make_item(1), make_item(2, title="Cooking", text="Soup.")]
    adapter.result = FetchResult("ok", items=items, state={"etag": '"v1"'})
    poll(first.source)
    second = services.subscribe(bob, "scripted", {"url": FEED_URL})
    assert subscription_backfilled_at(second) is None

    later = NOW + timedelta(hours=1)
    outcome = poll(first.source, now=later)
    assert (outcome.new_articles, outcome.new_inbox_items) == (0, 1)
    assert inbox_dedup_ids(alice) == ["id-1"]
    assert inbox_dedup_ids(bob) == ["id-1"]
    assert Event.objects.filter(workspace=alice).count() == 1
    assert Event.objects.filter(workspace=bob).count() == 1
    assert subscription_backfilled_at(second) == later

    poll(first.source, now=later + timedelta(hours=1))
    assert InboxItem.objects.count() == 2
    assert Event.objects.count() == 2


def test_backfill_waits_for_a_successful_poll(adapter, source, alice):
    subscription = subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult("not_modified")
    poll(source)
    adapter.result = FetchResult("error", error="HTTP 500")
    poll(source, now=NOW + timedelta(hours=1))
    assert subscription_backfilled_at(subscription) is None


def test_dedup_ids_differing_only_in_case_are_different_items(adapter, source, alice):
    subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult(
        "ok", items=[make_item(1, dedup_id="ABC"), make_item(2, dedup_id="abc")]
    )
    outcome = poll(source)
    assert (outcome.new_articles, outcome.new_inbox_items) == (2, 2)
    assert RecentItem.objects.count() == 2
    assert inbox_dedup_ids(alice) == ["ABC", "abc"]


def test_unknown_source_type_records_error_and_backs_off(adapter, alice):
    source = Source.objects.create(
        kind="uninstalled", config={}, fetch_key="b" * 64, interval_minutes=15, next_poll_at=NOW
    )
    outcome = poll(source, rng=ZeroJitter())
    source.refresh_from_db()
    assert (outcome.status, outcome.error) == ("error", "unknown source type")
    assert (source.last_status, source.consecutive_failures) == ("error", 1)
    assert source.next_poll_at == NOW + timedelta(minutes=30)


def test_storage_failure_is_recorded_as_an_internal_error(
    adapter, source, alice, monkeypatch, caplog
):
    def broken_rules(subscription):
        raise RuntimeError("cannot compile")

    monkeypatch.setattr(pipeline, "rule_set_for", broken_rules)
    Source.objects.filter(pk=source.pk).update(etag='"v1"', interval_minutes=15)
    subscribe(alice, source, ["linux"])
    adapter.result = FetchResult("ok", items=[make_item(1)], state={"etag": '"v2"'})
    outcome = poll(source, rng=ZeroJitter())
    source.refresh_from_db()
    assert (outcome.status, outcome.error) == ("error", "internal error")
    assert (source.last_status, source.last_error) == ("error", "internal error")
    assert source.consecutive_failures == 1
    assert source.next_poll_at == NOW + timedelta(minutes=30)
    assert source.etag == '"v1"'  # the failed write was rolled back
    assert not RecentItem.objects.exists()
    assert caplog.records[-1].exc_info is not None


def test_poll_stores_facts_for_unmatched_records_too(adapter, source, alice):
    subscribe(alice, source, ["nomatch"])
    adapter.result = FetchResult(
        "ok",
        items=[make_item(1)],
        severity_facts=[SeverityFact("CVE-2026-0001", "github", "high")],
        kev_catalog=[KevFact("CVE-2026-0002", date(2026, 12, 1), True)],
    )

    outcome = poll(source)

    assert Article.objects.count() == 0
    facts = {info.identifier: info for info in VulnerabilityInfo.objects.all()}
    assert facts["CVE-2026-0001"].github_severity == "high"
    assert facts["CVE-2026-0002"].kev_ransomware is True
    assert outcome.error == ""


def test_new_article_gets_its_bonus_at_match_time(adapter, source, alice):
    subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult(
        "ok",
        items=[
            make_item(1, identifiers=["CVE-2026-0001"]),
            make_item(2, identifiers=["CVE-2026-0003"]),
        ],
        severity_facts=[SeverityFact("CVE-2026-0003", "nvd", "high", Decimal("8.0"))],
        kev_catalog=[KevFact("CVE-2026-0001", date(2026, 12, 1), False)],
    )

    poll(source)

    bonuses = dict(Article.objects.values_list("dedup_id", "signal_bonus"))
    assert bonuses == {"id-1": 10, "id-2": 3}


def test_changed_article_gets_the_current_bonus(adapter, source, alice):
    subscribe(alice, source, keep_all_items=True)
    adapter.result = FetchResult("ok", items=[make_item(1, identifiers=["CVE-2026-0001"])])
    poll(source)
    adapter.result = FetchResult(
        "ok",
        items=[make_item(1, text="Patched.", identifiers=["CVE-2026-0001"])],
        kev_catalog=[KevFact("CVE-2026-0001", date(2026, 12, 1), False)],
    )

    poll(source, now=NOW + timedelta(hours=1))

    assert Article.objects.get().signal_bonus == 10


def test_a_shrinking_kev_catalog_is_reported_and_held(adapter, source):
    listed = [
        KevFact(f"CVE-2026-{number:04d}", date(2026, 12, 1), False)
        for number in range(MAX_KEV_REMOVALS_PER_POLL + 5)
    ]
    replace_kev_catalog(listed)
    adapter.result = FetchResult("ok", items=[], kev_catalog=[], skipped_items=1)

    outcome = poll(source)

    shrank = f"KEV catalog shrank by {len(listed)} entries; removals held"
    assert outcome.error == f"1 item skipped: not readable; {shrank}"
    assert VulnerabilityInfo.objects.filter(kev_added_on__isnull=False).count() == len(listed)


def test_poll_without_any_subscription_stores_facts_and_recent_items_only(adapter, source):
    adapter.result = FetchResult(
        "ok",
        items=[make_item(1)],
        kev_catalog=[KevFact("CVE-2026-0002", date(2026, 12, 1), True)],
    )

    outcome = poll(source)

    assert outcome.status == "ok"
    assert outcome.error == ""
    info = VulnerabilityInfo.objects.get(identifier="CVE-2026-0002")
    assert info.kev_ransomware is True
    assert RecentItem.objects.filter(source=source).count() == 1
    assert Article.objects.count() == 0
    assert InboxItem.objects.count() == 0
