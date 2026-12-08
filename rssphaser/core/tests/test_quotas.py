import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.models import User, Workspace
from rssphaser.core import starter
from rssphaser.core.models import InstanceSettings
from rssphaser.core.quotas import QuotaExceeded, check_room, room_left, skipped_for_quota_text
from rssphaser.feeds.models import FeedLink
from rssphaser.filtering.models import Keyword, KeywordList
from rssphaser.filtering.services import add_keywords_from_text, ensure_general_list
from rssphaser.sources.models import Source, Subscription

HTMX = {"HTTP_HX_REQUEST": "true"}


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


def set_quota(**limits):
    InstanceSettings.objects.update_or_create(pk=1, defaults=limits)


def subscribe_to_feeds(workspace, count):
    for number in range(count):
        source = Source.objects.create(kind="rss", config={}, fetch_key=f"{number:064d}")
        Subscription.objects.create(workspace=workspace, source=source, label=f"S{number}")


def test_check_room_limits_and_zero_means_unlimited(db):
    set_quota(quota_terms_per_list=3)

    check_room("terms", used=2)
    check_room("terms", used=1, adding=2)
    with pytest.raises(QuotaExceeded, match="3"):
        check_room("terms", used=3)
    with pytest.raises(QuotaExceeded):
        check_room("terms", used=1, adding=3)
    assert room_left("terms", used=1) == 2
    assert room_left("terms", used=5) == 0

    set_quota(quota_terms_per_list=0)
    check_room("terms", used=10_000, adding=10_000)
    assert room_left("terms", used=10_000) is None


def test_defaults_are_the_documented_limits(db):
    settings_row = InstanceSettings.get()
    assert settings_row.quota_subscriptions_per_workspace == 200
    assert settings_row.quota_wordlists_per_workspace == 50
    assert settings_row.quota_terms_per_list == 500
    assert settings_row.quota_feed_links_per_user == 20


def test_subscribing_past_the_limit_shows_a_form_error(logged_in, workspace):
    set_quota(quota_subscriptions_per_workspace=1)
    subscribe_to_feeds(workspace, 1)

    response = logged_in.post(
        reverse("source_new", args=[workspace.slug]), {"url": "https://example.org/new.xml"}
    )

    assert response.status_code == 200
    assert "limited to 1 subscriptions" in response.content.decode()
    assert Subscription.objects.filter(workspace=workspace).count() == 1
    assert not Source.objects.filter(config__url="https://example.org/new.xml").exists()


def test_an_existing_subscription_is_still_found_at_the_limit(logged_in, workspace):
    logged_in.post(reverse("source_new", args=[workspace.slug]), {"url": "https://a.example/f"})
    set_quota(quota_subscriptions_per_workspace=1)

    response = logged_in.post(
        reverse("source_new", args=[workspace.slug]), {"url": "https://a.example/f"}
    )

    assert response.status_code == 302


def test_creating_a_wordlist_past_the_limit_shows_a_form_error(logged_in, workspace):
    set_quota(quota_wordlists_per_workspace=2)  # the general list counts as one
    KeywordList.objects.create(workspace=workspace, name="One")

    response = logged_in.post(reverse("wordlist_list", args=[workspace.slug]), {"name": "Two"})

    assert response.status_code == 200
    assert "limited to 2 wordlists" in response.content.decode()
    assert KeywordList.objects.filter(workspace=workspace).count() == 2


def test_adding_a_term_past_the_limit_shows_a_message(logged_in, workspace):
    set_quota(quota_terms_per_list=1)
    wordlist = KeywordList.objects.create(workspace=workspace, name="Linux")
    Keyword.objects.create(keyword_list=wordlist, term="exim")

    response = logged_in.post(
        reverse("wordlist_term_add", args=[workspace.slug, wordlist.pk]),
        {"term": "sudo", "mode": "word", "kind": "include", "weight": 1},
        **HTMX,
    )

    assert response.status_code == 200
    assert "limited to 1 terms" in response.content.decode()
    assert wordlist.keywords.count() == 1


def test_bulk_paste_stops_at_the_limit_and_reports_the_skipped_lines(logged_in, workspace):
    set_quota(quota_terms_per_list=2)
    wordlist = KeywordList.objects.create(workspace=workspace, name="Linux")
    Keyword.objects.create(keyword_list=wordlist, term="exim")

    response = logged_in.post(
        reverse("wordlist_term_bulk", args=[workspace.slug, wordlist.pk]),
        {"lines": "sudo\nbash\nzsh", "mode": "word", "kind": "include"},
        follow=True,
    )

    text = " ".join(str(message) for message in response.context["messages"])
    assert "Saved 1 term." in text
    assert "2 items skipped because a limit was reached." in text
    assert wordlist.keywords.count() == 2


def test_bulk_add_counts_the_lines_skipped_for_quota(workspace):
    set_quota(quota_terms_per_list=1)
    wordlist = KeywordList.objects.create(workspace=workspace, name="Linux")

    result = add_keywords_from_text(wordlist, "a\nb\nc", mode="word", kind="include")

    assert (result.saved, result.skipped_for_quota) == (1, 2)


def test_feed_link_past_the_limit_shows_a_form_error(logged_in, user, workspace):
    set_quota(quota_feed_links_per_user=1)
    FeedLink.objects.create(user=user, workspace=workspace, label="old", token_hash="a" * 64)
    FeedLink.objects.create(
        user=user, workspace=workspace, label="gone", token_hash="b" * 64, revoked_at=timezone.now()
    )

    response = logged_in.post("/settings/feeds/", {"workspace": workspace.pk, "label": "new"})

    assert response.status_code == 200
    assert "limited to 1 feed links" in response.content.decode()
    assert FeedLink.objects.filter(user=user, revoked_at__isnull=True).count() == 1


def test_opml_import_stops_at_quota_and_reports_skips(logged_in, workspace):
    set_quota(quota_subscriptions_per_workspace=2)
    opml = (
        b"<opml><body>"
        + b"".join(
            b'<outline xmlUrl="https://example.org/%d.xml"/>' % number for number in range(5)
        )
        + b"</body></opml>"
    )
    upload = {"file": SimpleUploadedFile("feeds.opml", opml, content_type="text/x-opml")}

    response = logged_in.post(reverse("opml_import", args=[workspace.slug]), upload, follow=True)

    text = " ".join(str(message) for message in response.context["messages"])
    assert "2 added" in text
    assert "3 items skipped because a limit was reached." in text
    assert Subscription.objects.filter(workspace=workspace).count() == 2


def test_starter_pack_stops_at_the_limits_and_reports_the_skips(workspace):
    set_quota(quota_subscriptions_per_workspace=2, quota_terms_per_list=4)
    pack = starter.load_starter_pack(starter.default_pack_path())

    result = starter.apply_starter_pack(workspace, pack)

    assert (result.sources, result.keywords) == (2, 4)
    assert result.skipped_for_quota == 3 + 2
    assert Subscription.objects.filter(workspace=workspace).count() == 2


def _opml_upload(addresses):
    outlines = b"".join(b'<outline xmlUrl="%s"/>' % address for address in addresses)
    content = b"<opml><body>" + outlines + b"</body></opml>"
    return {"file": SimpleUploadedFile("feeds.opml", content, content_type="text/x-opml")}


def _flashed(response):
    return " ".join(str(message) for message in response.context["messages"])


def test_opml_after_the_limit_counts_each_feed_by_what_happened_to_it(logged_in, workspace):
    # Full at 2. Behind the limit: a new feed (skipped), one already subscribed (it needs no
    # room, so it is "already subscribed"), and one that is not an address (not valid).
    set_quota(quota_subscriptions_per_workspace=2)
    for address in ("https://a.example/f", "https://b.example/f"):
        logged_in.post(reverse("source_new", args=[workspace.slug]), {"url": address})
    set_quota(quota_subscriptions_per_workspace=2)
    upload = _opml_upload([b"https://c.example/f", b"https://a.example/f", b"not an address"])

    response = logged_in.post(reverse("opml_import", args=[workspace.slug]), upload, follow=True)

    text = _flashed(response)
    assert "0 added, 1 already subscribed, 1 not valid." in text
    assert "1 item skipped because a limit was reached." in text


def test_zero_means_unlimited_for_an_opml_import(logged_in, workspace):
    set_quota(quota_subscriptions_per_workspace=0)
    addresses = [b"https://%d.example/f" % number for number in range(5)]

    response = logged_in.post(
        reverse("opml_import", args=[workspace.slug]), _opml_upload(addresses), follow=True
    )

    assert "5 added" in _flashed(response)
    assert "skipped" not in _flashed(response)


def test_the_general_list_is_created_even_when_the_workspace_is_at_its_wordlist_limit(db):
    workspace = Workspace.objects.create(kind="team", name="T", slug="t")
    KeywordList.objects.create(workspace=workspace, name="One")
    set_quota(quota_wordlists_per_workspace=1)

    general_list = ensure_general_list(workspace)

    assert general_list.pk == workspace.general_list_id
    assert KeywordList.objects.filter(workspace=workspace).count() == 2


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (1, "1 item skipped because a limit was reached."),
        (3, "3 items skipped because a limit was reached."),
    ],
)
def test_the_skipped_text_has_singular_and_plural_forms(count, expected):
    assert skipped_for_quota_text(count) == expected
