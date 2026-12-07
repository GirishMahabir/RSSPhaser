from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article, InboxItem, RecentItem
from rssphaser.core import throttle
from rssphaser.core.models import InstanceSettings
from rssphaser.filtering.models import Keyword, KeywordList
from rssphaser.sources import views
from rssphaser.sources.errors import BlockedAddressError
from rssphaser.sources.http import HttpResult
from rssphaser.sources.models import Source, Subscription

HTMX = {"HTTP_HX_REQUEST": "true"}
FEED_URL = "https://example.org/feed.xml"
OPML = b"""<?xml version="1.0"?><opml version="2.0"><body>
<outline text="Wire" xmlUrl="https://example.org/wire.xml"/>
<outline text="Blog" xmlUrl="https://example.org/blog.xml"/>
<outline text="Secret" xmlUrl="https://user:pw@example.org/private.xml"/>
</body></opml>"""


class FakeHttp:
    """Answers every request with one scripted response, or raises it when it is an error."""

    def __init__(self, response):
        self.response = response
        self.requested = []

    def get(self, url, **kwargs):
        self.requested.append(url)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def page(body: str, content_type: str) -> HttpResult:
    return HttpResult(200, {"content-type": content_type}, body.encode(), "https://example.org/")


@pytest.fixture
def user(db):
    return User.objects.create_user("alice")


@pytest.fixture
def workspace(user):
    return user.personal_workspace


@pytest.fixture
def logged_in(client, user):
    client.force_login(user)
    return client


@pytest.fixture
def source(db):
    return Source.objects.create(
        kind="rss",
        config={"url": FEED_URL},
        fetch_key="a" * 64,
        display_url=FEED_URL,
        last_status=Source.Status.OK,
        last_polled_at=timezone.now(),
        last_new_items=4,
    )


@pytest.fixture
def subscription(workspace, source):
    return Subscription.objects.create(workspace=workspace, source=source, label="Wire")


@pytest.fixture
def github_enabled(db):
    settings = InstanceSettings.get()
    settings.adapter_github_advisories_enabled = True
    settings.save()


def url(name, workspace, *args):
    return reverse(name, args=[workspace.slug, *args])


def use_http(monkeypatch, response):
    fake = FakeHttp(response)
    monkeypatch.setattr(views, "make_http_client", lambda: fake)
    return fake


def test_list_shows_subscriptions_with_health(logged_in, workspace, subscription):
    response = logged_in.get(url("source_list", workspace))

    content = response.content.decode()
    assert response.status_code == 200
    assert "Wire" in content and FEED_URL in content
    assert [s.pk for s in response.context["subscriptions"]] == [subscription.pk]


def test_list_escapes_the_last_error(logged_in, workspace, subscription, source):
    source.last_status = Source.Status.ERROR
    source.last_error = "<script>alert(1)</script>"
    source.save()

    content = logged_in.get(url("source_list", workspace)).content.decode()

    assert "<script>alert(1)</script>" not in content
    assert "&lt;script&gt;" in content


def test_list_only_shows_this_workspaces_subscriptions(logged_in, workspace, source):
    other = User.objects.create_user("bob").personal_workspace
    Subscription.objects.create(workspace=other, source=source, label="Bob's")

    response = logged_in.get(url("source_list", workspace))

    assert list(response.context["subscriptions"]) == []


def test_new_page_offers_enabled_kinds(logged_in, workspace, github_enabled):
    response = logged_in.get(url("source_new", workspace))

    assert response.status_code == 200
    assert set(response.context["kinds"]) == {"rss", "github_advisories"}


def test_only_kinds_that_support_discovery_offer_it(logged_in, workspace, github_enabled):
    rss_page = logged_in.get(url("source_new", workspace), {"kind": "rss"})
    github_page = logged_in.get(url("source_new", workspace), {"kind": "github_advisories"})

    assert rss_page.context["can_discover"] is True
    assert github_page.context["can_discover"] is False


def test_subscribe_rss_by_address_does_not_fetch(logged_in, workspace, monkeypatch):
    fake = use_http(monkeypatch, RuntimeError("must not fetch"))

    response = logged_in.post(
        url("source_new", workspace), {"kind": "rss", "url": FEED_URL, "action": "subscribe"}
    )

    subscription = Subscription.objects.get(workspace=workspace)
    assert response.status_code == 302
    assert response.url == url("source_detail", workspace, subscription.pk)
    assert subscription.source.config == {"url": FEED_URL}
    assert fake.requested == []


def test_adding_a_source_twice_says_already_subscribed(logged_in, workspace):
    data = {"kind": "rss", "url": FEED_URL, "action": "subscribe"}

    first = logged_in.post(url("source_new", workspace), data, follow=True)
    second = logged_in.post(url("source_new", workspace), data, follow=True)

    assert [str(m) for m in first.context["messages"]] == ["Source added."]
    assert [str(m) for m in second.context["messages"]] == ["Already subscribed."]
    assert Subscription.objects.filter(workspace=workspace).count() == 1


def test_address_with_credentials_is_a_form_error(logged_in, workspace):
    response = logged_in.post(
        url("source_new", workspace),
        {"kind": "rss", "url": "https://user:pw@example.org/feed.xml", "action": "subscribe"},
    )

    assert response.status_code == 200
    assert "user name or password" in response.content.decode()
    assert not Subscription.objects.exists()


def test_github_form_refuses_empty_filters(logged_in, workspace, github_enabled):
    response = logged_in.post(
        url("source_new", workspace), {"kind": "github_advisories", "action": "subscribe"}
    )

    assert response.status_code == 200
    assert "Choose an ecosystem or a severity." in response.content.decode()
    assert not Subscription.objects.exists()


def test_subscribe_github_advisories(logged_in, workspace, github_enabled):
    data = {"kind": "github_advisories", "severity": "critical", "action": "subscribe"}

    response = logged_in.post(url("source_new", workspace), data)

    assert response.status_code == 302
    assert Subscription.objects.get(workspace=workspace).source.kind == "github_advisories"


def test_unknown_kind_is_a_404(logged_in, workspace):
    response = logged_in.post(url("source_new", workspace), {"kind": "nope"})

    assert response.status_code == 404


def test_disabled_kind_is_a_404(logged_in, workspace):
    response = logged_in.post(
        url("source_new", workspace), {"kind": "github_advisories", "severity": "high"}
    )

    assert response.status_code == 404


def test_html_page_offers_discovered_feeds(logged_in, workspace, monkeypatch):
    html = (
        '<html><head><link rel="alternate" type="application/rss+xml" href="/feed.xml">'
        '<link rel="alternate" type="application/atom+xml" href="https://example.org/atom">'
        "</head></html>"
    )
    fake = use_http(monkeypatch, page(html, "text/html; charset=utf-8"))

    response = logged_in.post(
        url("source_new", workspace),
        {"kind": "rss", "url": "https://example.org/", "action": "discover"},
    )

    assert response.status_code == 200
    assert response.context["discovered"] == [
        "https://example.org/feed.xml",
        "https://example.org/atom",
    ]
    assert fake.requested == ["https://example.org/"]
    assert not Subscription.objects.exists()


def test_html_page_without_feeds_is_a_form_error(logged_in, workspace, monkeypatch):
    use_http(monkeypatch, page("<html></html>", "text/html"))

    response = logged_in.post(
        url("source_new", workspace),
        {"kind": "rss", "url": "https://example.org/", "action": "discover"},
    )

    assert response.status_code == 200
    assert "No feeds were found" in response.content.decode()


def test_checking_an_address_that_is_a_feed_subscribes(logged_in, workspace, monkeypatch):
    use_http(monkeypatch, page("<rss/>", "application/rss+xml"))

    response = logged_in.post(
        url("source_new", workspace), {"kind": "rss", "url": FEED_URL, "action": "discover"}
    )

    assert response.status_code == 302
    assert Subscription.objects.get(workspace=workspace).source.config == {"url": FEED_URL}


def test_fetch_error_is_a_form_error(logged_in, workspace, monkeypatch):
    error = BlockedAddressError("intranet.example: resolves to a private address")
    use_http(monkeypatch, error)

    response = logged_in.post(
        url("source_new", workspace),
        {"kind": "rss", "url": "https://intranet.example/", "action": "discover"},
    )

    assert response.status_code == 200
    assert "resolves to a private address" in response.content.decode()
    assert not Subscription.objects.exists()


def test_detail_shows_health_but_not_the_raw_config(logged_in, workspace, source, subscription):
    source.config = {"url": f"{FEED_URL}?token=secret-value"}
    source.save()

    content = logged_in.get(url("source_detail", workspace, subscription.pk)).content.decode()

    assert "secret-value" not in content
    assert FEED_URL in content


def test_settings_toggles_persist(logged_in, workspace, subscription):
    data = {"label": "Renamed", "keep_all_items": "on"}  # enabled and general list left off

    response = logged_in.post(url("source_detail", workspace, subscription.pk), data)

    subscription.refresh_from_db()
    assert response.status_code == 302
    assert subscription.label == "Renamed"
    assert (subscription.enabled, subscription.use_general_list) == (False, False)
    assert subscription.keep_all_items is True


def test_blank_label_is_a_form_error(logged_in, workspace, subscription):
    response = logged_in.post(url("source_detail", workspace, subscription.pk), {"label": " "})

    subscription.refresh_from_db()
    assert response.status_code == 200
    assert "label" in response.context["settings_form"].errors
    assert subscription.label == "Wire"


def test_attach_and_detach_lists(logged_in, workspace, subscription):
    wordlist = KeywordList.objects.create(workspace=workspace, name="Linux")

    attach = logged_in.post(
        url("source_attach", workspace, subscription.pk), {"keyword_list": wordlist.pk}
    )
    attached = list(subscription.keyword_lists.all())
    detach = logged_in.post(
        url("source_detach", workspace, subscription.pk), {"keyword_list": wordlist.pk}
    )

    assert attach.status_code == detach.status_code == 302
    assert attached == [wordlist]
    assert not subscription.keyword_lists.exists()


def test_cannot_attach_another_workspaces_list(logged_in, workspace, subscription):
    other = User.objects.create_user("bob").personal_workspace
    foreign = KeywordList.objects.create(workspace=other, name="Foreign")

    logged_in.post(url("source_attach", workspace, subscription.pk), {"keyword_list": foreign.pk})

    assert not subscription.keyword_lists.exists()


def test_test_preview_uses_the_current_rule_set(logged_in, workspace, subscription, source):
    wordlist = KeywordList.objects.create(workspace=workspace, name="Linux")
    Keyword.objects.create(keyword_list=wordlist, term="exim")
    subscription.keyword_lists.add(wordlist)
    now = timezone.now()
    RecentItem.objects.create(source=source, dedup_id="1", title="Exim flaw", fetched_at=now)
    RecentItem.objects.create(source=source, dedup_id="2", title="Cake recipe", fetched_at=now)
    old = now - timedelta(days=9)
    RecentItem.objects.create(source=source, dedup_id="3", title="Old exim", fetched_at=old)

    response = logged_in.get(url("source_test", workspace, subscription.pk), **HTMX)

    result = response.context["result"]
    assert (result.examined, result.matched) == (2, 1)
    assert "Exim flaw" in response.content.decode()
    assert "<html" not in response.content.decode()


def test_test_preview_without_htmx_renders_the_page(logged_in, workspace, subscription):
    response = logged_in.get(url("source_test", workspace, subscription.pk))

    assert response.status_code == 200
    assert "<html" in response.content.decode()
    assert response.context["result"].examined == 0


def test_unsubscribe_asks_first_then_keeps_inbox_items(logged_in, workspace, subscription, source):
    article = Article.objects.create(source=source, dedup_id="x", title="Kept", content_hash="h")
    item = InboxItem.objects.create(workspace=workspace, article=article, subscription=subscription)
    confirm_url = url("source_unsubscribe", workspace, subscription.pk)

    asked = logged_in.get(confirm_url)
    assert asked.status_code == 200
    assert Subscription.objects.filter(pk=subscription.pk).exists()

    done = logged_in.post(confirm_url)

    item.refresh_from_db()
    assert done.status_code == 302
    assert not Subscription.objects.filter(pk=subscription.pk).exists()
    assert item.subscription is None
    assert Source.objects.filter(pk=source.pk).exists()


def test_other_workspaces_subscription_is_a_404(logged_in, workspace, source):
    other = User.objects.create_user("bob").personal_workspace
    foreign = Subscription.objects.create(workspace=other, source=source, label="Foreign")

    for name in ("source_detail", "source_test", "source_unsubscribe"):
        assert logged_in.get(url(name, workspace, foreign.pk)).status_code == 404
    for name in ("source_attach", "source_detach"):
        assert logged_in.post(url(name, workspace, foreign.pk)).status_code == 404


def test_non_member_gets_404_everywhere(client, db):
    outsider = User.objects.create_user("eve")
    owner = User.objects.create_user("alice")
    client.force_login(outsider)
    workspace = owner.personal_workspace

    for name in ("source_list", "source_new", "opml_export"):
        assert client.get(url(name, workspace)).status_code == 404
    assert client.post(url("opml_import", workspace)).status_code == 404


def test_changes_need_post(logged_in, workspace, subscription):
    assert logged_in.get(url("source_attach", workspace, subscription.pk)).status_code == 405
    assert logged_in.get(url("opml_import", workspace)).status_code == 405


def test_opml_export_downloads_rss_subscriptions(logged_in, workspace, subscription):
    response = logged_in.get(url("opml_export", workspace))

    assert response.status_code == 200
    assert response["Content-Disposition"].startswith("attachment")
    assert FEED_URL.encode() in response.content


def upload(content: bytes) -> dict:
    return {"file": SimpleUploadedFile("feeds.opml", content, content_type="text/x-opml")}


def test_opml_import_reports_created_existing_and_invalid(logged_in, workspace):
    existing = b'<opml><body><outline xmlUrl="https://example.org/wire.xml"/></body></opml>'
    first = logged_in.post(url("opml_import", workspace), upload(OPML), follow=True)
    second = logged_in.post(url("opml_import", workspace), upload(existing), follow=True)

    assert Subscription.objects.filter(workspace=workspace).count() == 2
    first_text = " ".join(str(m) for m in first.context["messages"])
    second_text = " ".join(str(m) for m in second.context["messages"])
    assert "2 added" in first_text and "1 not valid" in first_text
    assert "1 already subscribed" in second_text


def test_opml_import_entity_attack_is_refused(logged_in, workspace):
    bomb = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
        b'<opml><body><outline text="&b;" xmlUrl="https://example.org/a.xml"/></body></opml>'
    )

    response = logged_in.post(url("opml_import", workspace), upload(bomb), follow=True)

    messages = " ".join(str(m) for m in response.context["messages"])
    assert "not a valid OPML file" in messages
    assert not Subscription.objects.exists()


def test_opml_import_refuses_a_file_over_one_megabyte(logged_in, workspace):
    padding = b" " * (1024 * 1024 + 1)

    response = logged_in.post(url("opml_import", workspace), upload(OPML + padding), follow=True)

    messages = " ".join(str(m) for m in response.context["messages"])
    assert "too large" in messages
    assert not Subscription.objects.exists()


def test_opml_import_without_a_file_says_so(logged_in, workspace):
    response = logged_in.post(url("opml_import", workspace), follow=True)

    assert "Choose an OPML file" in " ".join(str(m) for m in response.context["messages"])


def test_opml_import_reads_at_most_500_outlines(logged_in, workspace, monkeypatch):
    from rssphaser.sources import opml_import

    monkeypatch.setattr(opml_import, "MAX_IMPORTED_OUTLINES", 2)
    outlines = "".join(f'<outline xmlUrl="https://example.org/{n}.xml"/>' for n in range(4))
    data = f"<opml><body>{outlines}</body></opml>".encode()

    response = logged_in.post(url("opml_import", workspace), upload(data), follow=True)

    messages = " ".join(str(m) for m in response.context["messages"])
    assert Subscription.objects.filter(workspace=workspace).count() == 2
    assert "2 added" in messages and "Only the first 2" in messages


def test_discovery_is_throttled_but_adding_by_address_is_not(logged_in, workspace, monkeypatch):
    monkeypatch.setattr(views, "DISCOVERY", throttle.Limit("discovery", 0, 600))
    new_url = reverse("source_new", args=[workspace.slug])
    address = {"kind": "rss", "url": "https://example.org/feed.xml"}

    discovering = logged_in.post(new_url, {**address, "action": views.DISCOVER_ACTION})
    adding = logged_in.post(new_url, address)

    assert discovering.status_code == 429
    assert adding.status_code == 302


def test_opml_import_is_throttled(logged_in, workspace):
    import_url = reverse("opml_import", args=[workspace.slug])
    for _ in range(throttle.OPML_IMPORT.limit):
        assert logged_in.post(import_url).status_code == 302

    assert logged_in.post(import_url).status_code == 429
