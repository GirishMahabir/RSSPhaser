from datetime import timedelta

from django.urls import reverse

from rssphaser.accounts.models import User
from rssphaser.articles.grouping import (
    GROUPING_WINDOW,
    MAX_GROUPING_IDENTIFIERS,
    grouping_keys,
    related_items,
)
from rssphaser.articles.tests.helpers import NOW, add_item
from rssphaser.sources.models import Source, Subscription

HTMX = {"HTTP_HX_REQUEST": "true"}
CVE = "CVE-2026-1111"


def other_subscription(workspace, label="Blog", key="b"):
    source = Source.objects.create(kind="rss", config={}, fetch_key=key * 64)
    return Subscription.objects.create(workspace=workspace, source=source, label=label)


def related_of(workspace, item):
    page_items = [type(item).objects.select_related("article").get(pk=item.pk)]
    return related_items(workspace, page_items, now=NOW).get(item.pk)


def test_grouping_keys_are_the_url_and_a_few_identifiers():
    assert grouping_keys("h1", ["CVE-2026-1", "CVE-2026-2"]) == {
        ("url", "h1"),
        ("id", "CVE-2026-1"),
        ("id", "CVE-2026-2"),
    }
    assert grouping_keys("", []) == set()


def test_same_canonical_url_from_two_sources_groups(workspace, subscription):
    blog = other_subscription(workspace)
    first = add_item(workspace, subscription, "a", canonical_url_hash="u1")
    second = add_item(workspace, blog, "b", canonical_url_hash="u1")
    related = related_of(workspace, first)
    assert related.source_count == 1
    assert related.item_ids == (second.pk,)


def test_same_cve_from_kev_and_rss_groups(workspace, subscription):
    kev = other_subscription(workspace, label="KEV")
    rss = add_item(workspace, subscription, "a", identifiers=[CVE])
    add_item(workspace, kev, "b", identifiers=[CVE])
    assert related_of(workspace, rss).source_count == 1


def test_same_source_never_counts_itself(workspace, subscription):
    first = add_item(workspace, subscription, "a", canonical_url_hash="u1")
    add_item(workspace, subscription, "b", canonical_url_hash="u1")
    assert related_of(workspace, first) is None


def test_roundup_identifiers_do_not_group(workspace, subscription):
    blog = other_subscription(workspace)
    many = [f"CVE-2026-{n}" for n in range(1, MAX_GROUPING_IDENTIFIERS + 2)]
    first = add_item(workspace, subscription, "a", identifiers=many)
    add_item(workspace, blog, "b", identifiers=many)
    assert related_of(workspace, first) is None


def test_other_workspaces_never_counted(workspace, subscription):
    stranger = User.objects.create_user("bob")
    theirs = other_subscription(stranger.personal_workspace)
    first = add_item(workspace, subscription, "a", identifiers=[CVE])
    add_item(stranger.personal_workspace, theirs, "b", identifiers=[CVE])
    assert related_of(workspace, first) is None


def test_items_older_than_the_window_ignored(workspace, subscription):
    blog = other_subscription(workspace)
    first = add_item(workspace, subscription, "a", identifiers=[CVE])
    old = NOW - GROUPING_WINDOW - timedelta(days=1)
    add_item(workspace, blog, "b", identifiers=[CVE], matched_at=old)
    assert related_of(workspace, first) is None


def test_the_page_shows_the_chip_with_a_plural(logged_in, workspace, subscription):
    first = add_item(workspace, subscription, "a", identifiers=[CVE])
    add_item(workspace, other_subscription(workspace), "b", identifiers=[CVE])
    body = logged_in.get(reverse("inbox", kwargs={"slug": workspace.slug})).content.decode()
    assert "Also reported by 1 source" in body
    add_item(workspace, other_subscription(workspace, key="c"), "c", identifiers=[CVE])
    body = logged_in.get(reverse("inbox", kwargs={"slug": workspace.slug})).content.decode()
    assert "Also reported by 2 sources" in body
    assert first.pk


def test_htmx_row_keeps_the_related_chip(logged_in, workspace, subscription):
    item = add_item(workspace, subscription, "a", identifiers=[CVE])
    add_item(workspace, other_subscription(workspace), "b", identifiers=[CVE])
    url = reverse("inbox_read", kwargs={"slug": workspace.slug, "pk": item.pk})
    assert "Also reported by 1 source" in logged_in.post(url, **HTMX).content.decode()


def test_preview_lists_related_items(logged_in, workspace, subscription):
    item = add_item(workspace, subscription, "a", identifiers=[CVE])
    other = add_item(
        workspace, other_subscription(workspace), "b", title="Same flaw", identifiers=[CVE]
    )
    url = reverse("inbox_preview", kwargs={"slug": workspace.slug, "pk": item.pk})
    body = logged_in.get(url, **HTMX).content.decode()
    assert "Same flaw" in body
    assert "Blog" in body
    assert reverse("inbox_preview", kwargs={"slug": workspace.slug, "pk": other.pk}) in body
