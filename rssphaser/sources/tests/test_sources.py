from datetime import timedelta

import pytest
from django import forms
from django.contrib.admin.sites import site
from django.core.exceptions import ValidationError
from django.utils import timezone

from rssphaser.accounts.models import User
from rssphaser.core.models import InstanceSettings
from rssphaser.filtering.models import Keyword, KeywordList
from rssphaser.filtering.services import ensure_general_list
from rssphaser.sources import adapters
from rssphaser.sources.adapters import (
    UnknownAdapterError,
    enabled_adapters,
    get_adapter,
    register_adapter,
)
from rssphaser.sources.adapters.base import FetchResult, NormalizedItem, SourceAdapter, fetch_key
from rssphaser.sources.admin import SourceAdmin
from rssphaser.sources.masking import masked_url
from rssphaser.sources.models import Source, Subscription
from rssphaser.sources.services import AdapterDisabledError, lists_for, rule_set_for, subscribe

# sha256 of 'fake\n{"a":1,"b":2}', computed with sha256sum.
FAKE_FETCH_KEY = "820b32551835c77cce47f41506615bed6ba55e3cbe332df2ae1587010bd5611a"


class FakeForm(forms.Form):
    url = forms.URLField()


class FakeAdapter(SourceAdapter):
    kind = "fake"
    label = "Fake"
    minimum_interval_minutes = 1

    def config_form_class(self):
        return FakeForm

    def canonical_config(self, raw):
        if "url" not in raw:
            raise ValidationError("url is required")
        return {"url": raw["url"].strip()}

    def display_url(self, config):
        return config["url"]

    def fetch(self, source, http):
        return FetchResult(status="ok")


class SwitchedOffAdapter(FakeAdapter):
    """Has an instance switch (``adapter_github_advisories_enabled``) that is off by default."""

    kind = "github_advisories"


@pytest.fixture
def fake_adapter(monkeypatch):
    monkeypatch.setattr(adapters, "_registry", {})
    monkeypatch.setattr(adapters, "_entry_points_loaded", True)
    register_adapter(FakeAdapter())
    register_adapter(SwitchedOffAdapter())


@pytest.fixture
def workspace(db):
    return User.objects.create_user("alice").personal_workspace


def make_list(workspace, name, terms=()):
    keyword_list = KeywordList.objects.create(workspace=workspace, name=name)
    for term in terms:
        Keyword.objects.create(keyword_list=keyword_list, term=term)
    return keyword_list


def test_fetch_key_is_stable():
    assert fetch_key("fake", {"b": 2, "a": 1}) == FAKE_FETCH_KEY


def test_fetch_result_defaults_are_not_shared():
    first, second = FetchResult(status="ok"), FetchResult(status="ok")
    first.items.append(NormalizedItem("id", "t", "l", "<p>h</p>", "h"))
    assert second.items == []
    assert first.state is not second.state


def test_two_workspaces_share_one_source(fake_adapter, workspace):
    other = User.objects.create_user("bob").personal_workspace
    first = subscribe(workspace, "fake", {"url": "https://example.com/a"}, label="A")
    second = subscribe(other, "fake", {"url": "https://example.com/a"}, label="B")
    assert first.source == second.source
    assert Source.objects.count() == 1
    assert (first.label, second.label) == ("A", "B")
    assert first.source.next_poll_at is not None
    assert first.source.display_url == "https://example.com/a"


def test_new_subscriber_makes_an_existing_source_fetch_everything_now(fake_adapter, workspace):
    first = subscribe(workspace, "fake", {"url": "https://example.com/a"})
    later = timezone.now() + timedelta(hours=1)
    Source.objects.update(
        etag='"v1"', last_modified="Mon", cursor={"updated_since": "x"}, next_poll_at=later
    )
    other = User.objects.create_user("bob").personal_workspace
    before = timezone.now()
    subscribe(other, "fake", {"url": "https://example.com/a"})
    source = Source.objects.get(pk=first.source_id)
    assert (source.etag, source.last_modified, source.cursor) == ("", "", {})
    assert before <= source.next_poll_at <= timezone.now()


def test_subscribing_again_keeps_the_source_state(fake_adapter, workspace):
    subscribe(workspace, "fake", {"url": "https://example.com/a"})
    Source.objects.update(etag='"v1"', cursor={"updated_since": "x"}, next_poll_at=None)
    subscribe(workspace, "fake", {"url": "https://example.com/a"})
    source = Source.objects.get()
    assert source.etag == '"v1"'
    assert source.cursor == {"updated_since": "x"}
    assert source.next_poll_at is None


def test_new_subscription_is_not_backfilled_yet(fake_adapter, workspace):
    assert subscribe(workspace, "fake", {"url": "https://example.com/a"}).backfilled_at is None


def test_subscribing_twice_returns_same_subscription(fake_adapter, workspace):
    first = subscribe(workspace, "fake", {"url": "https://example.com/a"}, label="One")
    again = subscribe(workspace, "fake", {"url": "https://example.com/a"}, label="Two")
    assert again.pk == first.pk
    assert again.label == "One"
    assert Subscription.objects.count() == 1


def test_disabled_adapter_is_refused(fake_adapter, workspace):
    assert not InstanceSettings.get().adapter_github_advisories_enabled
    with pytest.raises(AdapterDisabledError):
        subscribe(workspace, "github_advisories", {"url": "https://example.com/a"})
    assert "github_advisories" not in enabled_adapters()
    assert "fake" in enabled_adapters()


def test_unknown_kind_is_refused(fake_adapter, workspace):
    with pytest.raises(UnknownAdapterError):
        subscribe(workspace, "nope", {})
    with pytest.raises(UnknownAdapterError):
        get_adapter("nope")


def test_invalid_config_creates_nothing(fake_adapter, workspace):
    with pytest.raises(ValidationError):
        subscribe(workspace, "fake", {})
    assert not Source.objects.exists()


def test_broken_entry_point_is_skipped(fake_adapter, monkeypatch, caplog):
    class BrokenEntryPoint:
        name = "broken"

        def load(self):
            raise ImportError("boom")

    monkeypatch.setattr(adapters, "entry_points", lambda group: [BrokenEntryPoint()])
    monkeypatch.setattr(adapters, "_entry_points_loaded", False)
    assert "fake" in adapters.all_adapters()
    assert "broken" in caplog.text


def test_lists_for_respects_general_switch(workspace):
    general = ensure_general_list(workspace)
    later = make_list(workspace, "Later")
    earlier = make_list(workspace, "Earlier")
    source = Source.objects.create(kind="fake", config={}, fetch_key="k1")
    subscription = Subscription.objects.create(workspace=workspace, source=source, label="x")
    subscription.keyword_lists.add(later, earlier)
    assert lists_for(subscription) == [general, later, earlier]
    subscription.keyword_lists.add(general)  # attached and general: still listed once
    assert lists_for(subscription) == [general, later, earlier]
    subscription.keyword_lists.remove(general)
    subscription.use_general_list = False
    assert lists_for(subscription) == [later, earlier]


def test_rule_set_for_keep_all(workspace):
    general = ensure_general_list(workspace)
    Keyword.objects.create(keyword_list=general, term="kernel")
    source = Source.objects.create(kind="fake", config={}, fetch_key="k2")
    subscription = Subscription.objects.create(workspace=workspace, source=source, label="x")
    rules = rule_set_for(subscription)
    assert not rules.keep_all
    assert rules.has_include_terms
    subscription.keep_all_items = True
    assert rule_set_for(subscription).keep_all


def test_masked_url_hides_credentials_and_query():
    assert masked_url("https://user:pw@example.com/feed?token=abc") == "https://example.com/feed?…"
    assert masked_url("https://example.com:8443/feed") == "https://example.com:8443/feed"
    assert masked_url("") == ""


def test_source_admin_is_read_only_but_deletable(rf, admin_user):
    request = rf.get("/")
    request.user = admin_user
    source_admin = SourceAdmin(Source, site)
    source = Source(kind="fake", display_url="https://x.example/f?k=1")
    assert not source_admin.has_add_permission(request)
    assert not source_admin.has_change_permission(request, source)
    assert source_admin.has_delete_permission(request, source)
    assert "config" not in source_admin.get_fields(request, source)
    assert source_admin.shown_url(source) == "https://x.example/f?…"
    assert Subscription not in site._registry


def test_rule_set_for_query_count(workspace, django_assert_max_num_queries):
    general = ensure_general_list(workspace)
    source = Source.objects.create(kind="fake", config={}, fetch_key="k3")
    subscription = Subscription.objects.create(workspace=workspace, source=source, label="x")
    subscription.keyword_lists.add(make_list(workspace, "One"), make_list(workspace, "Two"))
    for keyword_list in KeywordList.objects.all():
        Keyword.objects.bulk_create(
            Keyword(keyword_list=keyword_list, term=f"term{n}") for n in range(4)
        )
    subscription = Subscription.objects.get(pk=subscription.pk)
    # The workspace, the lists, and their keywords.
    with django_assert_max_num_queries(3):
        rules = rule_set_for(subscription)
    assert [rule.list_id for rule in rules.lists][0] == general.pk
    assert len(rules.lists) == 3
