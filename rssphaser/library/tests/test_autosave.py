import random
from datetime import UTC, datetime, timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.articles.models import Article, InboxItem
from rssphaser.core import throttle
from rssphaser.core.models import InstanceSettings
from rssphaser.filtering import services as filtering_services
from rssphaser.filtering.models import Keyword
from rssphaser.library import autosave, items
from rssphaser.library.models import AutoSaveRule, Collection, CollectionShare, SavedArticle
from rssphaser.sources import adapters, pipeline
from rssphaser.sources.adapters import register_adapter
from rssphaser.sources.adapters.base import FetchResult
from rssphaser.sources.models import Source, Subscription
from rssphaser.sources.tests.test_pipeline import FakeHttp, ScriptedAdapter, make_item

pytestmark = pytest.mark.usefixtures("collections_on")

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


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
    return make_subscription(workspace, "a")


def make_subscription(workspace, letter, label="Wire"):
    source = Source.objects.create(kind="rss", config={}, fetch_key=letter * 64)
    return Subscription.objects.create(workspace=workspace, source=source, label=label)


def wordlist(workspace, name, *terms):
    keyword_list = filtering_services.create_list(workspace, name)
    for term in terms:
        Keyword.objects.create(keyword_list=keyword_list, term=term)
    return keyword_list


def make_rule(collection, *terms, name="Kernel", **options):
    keyword_list = wordlist(collection.workspace, f"{name} words", *terms)
    return autosave.create_rule(collection, name=name, keyword_lists=[keyword_list], **options)


def add_item(workspace, subscription, name, *, title=None, text="", matched_at=None):
    article = Article.objects.create(
        source=subscription.source,
        dedup_id=name,
        title=title or name,
        text=text,
        link=f"https://example.com/{name}",
        content_hash="b" * 64,
    )
    return InboxItem.objects.create(
        workspace=workspace,
        article=article,
        subscription=subscription,
        matched_at=matched_at or timezone.now(),
    )


def saved_rows():
    return SavedArticle.objects.filter(via="rule")


def url(name, workspace, collection, *more):
    return reverse(name, args=[workspace.slug, collection.pk, *more])


# The pipeline


@pytest.fixture
def adapter(monkeypatch):
    monkeypatch.setattr(adapters, "_registry", {})
    monkeypatch.setattr(adapters, "_entry_points_loaded", True)
    scripted = ScriptedAdapter()
    register_adapter(scripted)
    return scripted


@pytest.fixture
def polled(adapter, workspace):
    source = Source.objects.create(
        kind="scripted", config={"url": "https://example.com/feed"}, fetch_key="c" * 64
    )
    Keyword.objects.create(keyword_list=workspace.general_list, term="linux")
    Subscription.objects.create(workspace=workspace, source=source, label="Feed")
    adapter.result = FetchResult("ok", items=[make_item(1)])
    return source


def poll(source, now=NOW):
    return pipeline.poll_source(
        source.pk,
        http=FakeHttp(),
        now=now,
        rng=random.Random(0),  # noqa: S311
    )


def test_rule_saves_matching_new_item_once(polled, collection):
    make_rule(collection, "kernel")

    poll(polled)
    poll(polled, now=NOW + timedelta(hours=1))

    assert saved_rows().count() == 1


def test_poll_with_rules_still_one_transaction(polled, collection, monkeypatch):
    make_rule(collection, "kernel")

    def broken(*args, **kwargs):
        raise RuntimeError("cannot match")

    monkeypatch.setattr(autosave, "match", broken)

    outcome = poll(polled)

    polled.refresh_from_db()
    assert outcome.status == "error"
    assert polled.last_status == "error"
    assert not InboxItem.objects.exists()
    assert not SavedArticle.objects.exists()


# Evaluation


def test_rule_respects_source_scope(workspace, collection, subscription):
    other = make_subscription(workspace, "d", label="Other")
    make_rule(collection, "kernel", subscriptions=[subscription])
    wanted = add_item(workspace, subscription, "wanted", title="kernel flaw")
    add_item(workspace, other, "unwanted", title="kernel flaw")

    saved = autosave.save_by_rules(list(InboxItem.objects.values_list("pk", flat=True)))

    assert saved == 1
    assert saved_rows().get().article_id == wanted.article_id


def test_scoped_rule_skips_item_whose_subscription_is_gone(workspace, collection, subscription):
    make_rule(collection, "kernel", subscriptions=[subscription])
    orphan = add_item(workspace, subscription, "orphan", title="kernel flaw")
    InboxItem.objects.filter(pk=orphan.pk).update(subscription=None)

    assert autosave.save_by_rules([orphan.pk]) == 0


def test_unscoped_rule_takes_item_whose_subscription_is_gone(workspace, collection, subscription):
    make_rule(collection, "kernel")
    orphan = add_item(workspace, subscription, "orphan", title="kernel flaw")
    InboxItem.objects.filter(pk=orphan.pk).update(subscription=None)

    assert autosave.save_by_rules([orphan.pk]) == 1
    assert saved_rows().get().source_label == "example.com"


def test_title_only_rule_ignores_body(workspace, collection, subscription):
    make_rule(collection, "kernel", match_in="title")
    body_only = add_item(workspace, subscription, "a", title="Advisory", text="a kernel flaw")
    in_title = add_item(workspace, subscription, "b", title="Kernel flaw", text="")

    assert autosave.save_by_rules([body_only.pk, in_title.pk]) == 1
    assert saved_rows().get().article_id == in_title.article_id


def test_title_and_body_rule_reads_the_body(workspace, collection, subscription):
    make_rule(collection, "kernel")
    body_only = add_item(workspace, subscription, "a", title="Advisory", text="a kernel flaw")

    assert autosave.save_by_rules([body_only.pk]) == 1


def test_rule_records_rule_and_terms(workspace, collection, subscription):
    rule = make_rule(collection, "kernel", "flaw")
    item = add_item(workspace, subscription, "x", title="Kernel flaw")

    autosave.save_by_rules([item.pk])

    saved = saved_rows().get()
    assert saved.rule == rule
    assert sorted(saved.matched_terms) == ["flaw", "kernel"]
    assert saved.source_label == "Wire"


def test_rule_never_revives_a_removed_item(workspace, collection, subscription):
    make_rule(collection, "kernel")
    item = add_item(workspace, subscription, "x", title="Kernel flaw")
    autosave.save_by_rules([item.pk])
    items.remove(saved_rows().get())

    assert autosave.save_by_rules([item.pk]) == 0
    assert saved_rows().get().removed_at is not None


def test_rule_needs_target_in_its_workspace(workspace, collection, subscription):
    stranger = User.objects.create_user("mallory").personal_workspace
    forged = Collection.objects.create(workspace=stranger, name="Forged")
    rule = make_rule(collection, "kernel")
    AutoSaveRule.objects.filter(pk=rule.pk).update(target=forged)
    item = add_item(workspace, subscription, "x", title="Kernel flaw")

    assert autosave.save_by_rules([item.pk]) == 0
    assert not SavedArticle.objects.exists()


def test_rule_without_target_or_disabled_saves_nothing(workspace, collection, subscription):
    first = make_rule(collection, "kernel")
    second = make_rule(collection, "kernel", name="Second")
    AutoSaveRule.objects.filter(pk=first.pk).update(target=None)
    autosave.set_enabled(second, False)
    item = add_item(workspace, subscription, "x", title="Kernel flaw")

    assert autosave.save_by_rules([item.pk]) == 0


def test_rules_off_while_switch_off(workspace, collection, subscription):
    make_rule(collection, "kernel")
    item = add_item(workspace, subscription, "x", title="Kernel flaw")
    InstanceSettings.objects.update(collections_enabled=False)

    assert autosave.save_by_rules([item.pk]) == 0
    assert not SavedArticle.objects.exists()


def test_apply_to_last_7_days(workspace, collection, subscription):
    rule = make_rule(collection, "kernel")
    recent = add_item(
        workspace,
        subscription,
        "recent",
        title="Kernel flaw",
        matched_at=timezone.now() - timedelta(days=3),
    )
    add_item(
        workspace,
        subscription,
        "old",
        title="Kernel flaw",
        matched_at=timezone.now() - timedelta(days=10),
    )

    assert autosave.apply_to_recent(rule) == 1
    assert autosave.apply_to_recent(rule) == 0
    assert saved_rows().get().article_id == recent.article_id


# Rules themselves


def test_create_rule_refuses_foreign_lists_and_subscriptions(workspace, collection):
    stranger = User.objects.create_user("mallory").personal_workspace
    foreign_list = wordlist(stranger, "Theirs", "kernel")
    foreign_subscription = make_subscription(stranger, "e")
    own_list = wordlist(workspace, "Mine", "kernel")

    with pytest.raises(autosave.ValidationError):
        autosave.create_rule(collection, name="x", keyword_lists=[foreign_list])
    with pytest.raises(autosave.ValidationError):
        autosave.create_rule(
            collection, name="x", keyword_lists=[own_list], subscriptions=[foreign_subscription]
        )
    assert not AutoSaveRule.objects.exists()


def test_create_rule_checks_the_quota(workspace, collection):
    InstanceSettings.objects.update(quota_auto_save_rules_per_workspace=1)
    make_rule(collection, "kernel")

    with pytest.raises(autosave.ValidationError):
        make_rule(collection, "kernel", name="Second")


def test_delete_rule_keeps_saved_rows(workspace, collection, subscription):
    rule = make_rule(collection, "kernel")
    item = add_item(workspace, subscription, "x", title="Kernel flaw")
    autosave.save_by_rules([item.pk])

    autosave.delete_rule(rule)

    assert saved_rows().get().rule is None


# Views


@pytest.fixture
def owner_client(client, user):
    client.force_login(user)
    return client


def new_rule_data(keyword_list, **extra):
    return {
        "name": "Kernel items",
        "keyword_lists": [keyword_list.pk],
        "match_in": "title",
        **extra,
    }


def test_owner_creates_toggles_applies_and_deletes_a_rule(
    owner_client, workspace, collection, subscription
):
    keyword_list = wordlist(workspace, "Linux", "kernel")
    add_item(workspace, subscription, "x", title="Kernel flaw")

    created = owner_client.post(
        url("rule_new", workspace, collection),
        new_rule_data(keyword_list, subscriptions=[subscription.pk]),
    )

    rule = AutoSaveRule.objects.get()
    assert created.status_code == 302
    assert (rule.target, rule.match_in) == (collection, "title")
    assert list(rule.subscriptions.all()) == [subscription]

    applied = owner_client.post(url("rule_apply", workspace, collection, rule.pk), follow=True)
    assert "1" in "".join(str(message) for message in applied.context["messages"])
    assert saved_rows().count() == 1

    owner_client.post(url("rule_toggle", workspace, collection, rule.pk))
    rule.refresh_from_db()
    assert rule.enabled is False

    owner_client.post(url("rule_delete", workspace, collection, rule.pk))
    assert not AutoSaveRule.objects.exists()


def test_detail_page_lists_rules_for_owner(owner_client, workspace, collection):
    make_rule(collection, "kernel", name="Linux items")

    page = owner_client.get(url("collection_detail", workspace, collection))

    assert "Linux items" in page.content.decode()


def test_form_refuses_lists_of_another_workspace(owner_client, workspace, collection):
    stranger = User.objects.create_user("mallory").personal_workspace
    foreign_list = wordlist(stranger, "Theirs", "kernel")

    response = owner_client.post(
        url("rule_new", workspace, collection), new_rule_data(foreign_list)
    )

    assert response.status_code == 200
    assert not AutoSaveRule.objects.exists()


def test_only_owner_creates_rules(client, workspace, collection):
    keyword_list = wordlist(workspace, "Linux", "kernel")
    rule = make_rule(collection, "kernel")
    editor = User.objects.create_user("eddie")
    WorkspaceMember.objects.create(workspace=workspace, user=editor, role="member")
    viewer = User.objects.create_user("vera")
    CollectionShare.objects.create(collection=collection, user=viewer, role="viewer")
    actions = [
        ("rule_new", ()),
        ("rule_toggle", (rule.pk,)),
        ("rule_delete", (rule.pk,)),
        ("rule_apply", (rule.pk,)),
    ]

    for person in (editor, viewer):
        client.force_login(person)
        for name, args in actions:
            address = reverse(name, args=[workspace.slug, collection.pk, *args])
            assert client.post(address, new_rule_data(keyword_list)).status_code == 404

    assert AutoSaveRule.objects.count() == 1
    assert AutoSaveRule.objects.get().enabled is True


def test_apply_is_throttled(owner_client, workspace, collection):
    rule = make_rule(collection, "kernel")
    address = url("rule_apply", workspace, collection, rule.pk)

    codes = [owner_client.post(address).status_code for _ in range(throttle.APPLY_RULE.limit + 1)]

    assert codes[-1] == 429


# Wordlist deletion


def test_deleting_a_rules_only_wordlist_disables_it(owner_client, workspace, collection):
    only = make_rule(collection, "kernel", name="Only")
    keyword_list = only.keyword_lists.get()
    shared = wordlist(workspace, "Second", "flaw")
    paired = autosave.create_rule(collection, name="Paired", keyword_lists=[keyword_list, shared])
    address = reverse("wordlist_delete", args=[workspace.slug, keyword_list.pk])

    page = owner_client.get(address)
    owner_client.post(address)

    assert "Only" in page.content.decode()
    assert "Reading" in page.content.decode()
    assert AutoSaveRule.objects.get(pk=only.pk).enabled is False
    assert AutoSaveRule.objects.get(pk=paired.pk).enabled is True
