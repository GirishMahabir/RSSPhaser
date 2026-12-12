from datetime import timedelta

import pytest
from django.urls import reverse

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.articles.models import InboxMark, VulnerabilityInfo
from rssphaser.articles.tests.helpers import NOW, add_item
from rssphaser.core.models import InstanceSettings
from rssphaser.filtering.models import KeywordList
from rssphaser.sources.models import Source, Subscription

HTMX = {"HTTP_HX_REQUEST": "true"}


def inbox_url(workspace, **query):
    url = reverse("inbox", kwargs={"slug": workspace.slug})
    if query:
        url += "?" + "&".join(f"{key}={value}" for key, value in query.items())
    return url


def item_url(name, workspace, item):
    return reverse(name, kwargs={"slug": workspace.slug, "pk": item.pk})


def shown_ids(response):
    return [item.pk for item in response.context["page"].object_list]


def test_inbox_lists_newest_first_and_paginates(logged_in, workspace, subscription):
    items = [
        add_item(workspace, subscription, f"a{n}", published_at=NOW - timedelta(minutes=n))
        for n in range(55)
    ]
    first = logged_in.get(inbox_url(workspace))
    assert shown_ids(first) == [item.pk for item in items[:50]]
    second = logged_in.get(inbox_url(workspace, page=2))
    assert shown_ids(second) == [item.pk for item in items[50:]]


def test_inbox_orders_undated_last(logged_in, workspace, subscription):
    undated = add_item(workspace, subscription, "undated", published_at=None)
    old = add_item(workspace, subscription, "old", published_at=NOW - timedelta(days=30))
    new = add_item(workspace, subscription, "new")
    response = logged_in.get(inbox_url(workspace))
    assert shown_ids(response) == [new.pk, old.pk, undated.pk]


def test_inbox_needs_login_and_membership(client, workspace):
    assert client.get(inbox_url(workspace)).status_code == 302
    client.force_login(User.objects.create_user("mallory"))
    assert client.get(inbox_url(workspace)).status_code == 404


def test_inbox_hides_other_workspaces_items(logged_in, user, workspace, subscription):
    other = User.objects.create_user("bob")
    other_source = Source.objects.create(kind="rss", config={}, fetch_key="c" * 64)
    other_subscription = Subscription.objects.create(
        workspace=other.personal_workspace, source=other_source, label="Theirs"
    )
    add_item(other.personal_workspace, other_subscription, "secret")
    mine = add_item(workspace, subscription, "mine")
    assert shown_ids(logged_in.get(inbox_url(workspace))) == [mine.pk]


def test_filter_by_source_and_ignores_other_workspaces_source(logged_in, workspace, subscription):
    other_source = Source.objects.create(kind="rss", config={}, fetch_key="d" * 64)
    other = Subscription.objects.create(workspace=workspace, source=other_source, label="Other")
    first = add_item(workspace, subscription, "first")
    add_item(workspace, other, "second")
    response = logged_in.get(inbox_url(workspace, source=subscription.pk))
    assert shown_ids(response) == [first.pk]
    foreign = Subscription.objects.create(
        workspace=User.objects.create_user("eve").personal_workspace,
        source=other_source,
        label="Foreign",
    )
    response = logged_in.get(inbox_url(workspace, source=foreign.pk))
    assert response.status_code == 200
    assert len(shown_ids(response)) == 2  # an invalid choice is ignored, so it leaks nothing


def test_filter_by_wordlist_uses_the_subscriptions_it_is_attached_to(
    logged_in, workspace, subscription
):
    wordlist = KeywordList.objects.create(workspace=workspace, name="Linux")
    other_source = Source.objects.create(kind="rss", config={}, fetch_key="d" * 64)
    other = Subscription.objects.create(workspace=workspace, source=other_source, label="Other")
    subscription.keyword_lists.add(wordlist)
    attached = add_item(workspace, subscription, "attached")
    add_item(workspace, other, "unattached")
    response = logged_in.get(inbox_url(workspace, list=wordlist.pk))
    assert shown_ids(response) == [attached.pk]


def test_filter_by_text_is_case_insensitive_over_title_and_text(logged_in, workspace, subscription):
    in_title = add_item(workspace, subscription, "t", title="Exim Flaw")
    in_text = add_item(workspace, subscription, "x", text="about EXIM relays")
    add_item(workspace, subscription, "n", title="Unrelated")
    response = logged_in.get(inbox_url(workspace, q="exim"))
    assert set(shown_ids(response)) == {in_title.pk, in_text.pk}


def test_filter_by_days(logged_in, workspace, subscription):
    recent = add_item(workspace, subscription, "recent", matched_at=NOW - timedelta(hours=2))
    add_item(workspace, subscription, "old", matched_at=NOW - timedelta(days=10))
    assert shown_ids(logged_in.get(inbox_url(workspace, days=7))) == [recent.pk]
    assert len(shown_ids(logged_in.get(inbox_url(workspace, days=30)))) == 2


def test_filter_unread_only(logged_in, user, workspace, subscription):
    read = add_item(workspace, subscription, "read")
    unread = add_item(workspace, subscription, "unread", published_at=NOW - timedelta(days=1))
    InboxMark.objects.create(user=user, item=read, read_at=NOW)
    assert shown_ids(logged_in.get(inbox_url(workspace, unread=1))) == [unread.pk]
    assert len(shown_ids(logged_in.get(inbox_url(workspace)))) == 2


def test_read_and_dismiss_are_per_user(logged_in, user, workspace, subscription, client):
    colleague = User.objects.create_user("carol")
    WorkspaceMember.objects.create(workspace=workspace, user=colleague)
    item = add_item(workspace, subscription, "shared")
    logged_in.post(item_url("inbox_read", workspace, item))
    assert InboxMark.objects.get(user=user, item=item).read_at is not None
    logged_in.post(item_url("inbox_dismiss", workspace, item))
    assert shown_ids(logged_in.get(inbox_url(workspace))) == []
    assert not InboxMark.objects.filter(user=colleague).exists()
    client.force_login(colleague)
    response = client.get(inbox_url(workspace))
    assert shown_ids(response) == [item.pk]
    assert response.context["page"].object_list[0].is_read is False


def test_undo_brings_a_dismissed_item_back(logged_in, user, workspace, subscription):
    item = add_item(workspace, subscription, "x")
    logged_in.post(item_url("inbox_dismiss", workspace, item))
    logged_in.post(item_url("inbox_undo", workspace, item))
    assert InboxMark.objects.get(user=user, item=item).dismissed_at is None
    assert shown_ids(logged_in.get(inbox_url(workspace))) == [item.pk]


def test_item_actions_answer_htmx_with_the_item_and_others_by_redirect(
    logged_in, workspace, subscription
):
    item = add_item(workspace, subscription, "x", title="Exim flaw")
    response = logged_in.post(item_url("inbox_dismiss", workspace, item), **HTMX)
    assert response.status_code == 200
    assert f'id="item-{item.pk}"' in response.content.decode()
    assert "Undo" in response.content.decode()
    response = logged_in.post(item_url("inbox_undo", workspace, item))
    assert response.status_code == 302
    assert response.url == inbox_url(workspace)


def test_item_actions_need_post_and_the_right_workspace(logged_in, workspace, subscription):
    other = User.objects.create_user("bob")
    other_source = Source.objects.create(kind="rss", config={}, fetch_key="e" * 64)
    other_subscription = Subscription.objects.create(
        workspace=other.personal_workspace, source=other_source, label="Theirs"
    )
    foreign = add_item(other.personal_workspace, other_subscription, "foreign")
    assert logged_in.get(item_url("inbox_read", workspace, foreign)).status_code == 405
    assert logged_in.post(item_url("inbox_read", workspace, foreign)).status_code == 404
    assert logged_in.get(item_url("inbox_preview", workspace, foreign)).status_code == 404
    assert not InboxMark.objects.exists()


def test_bulk_actions_apply_only_to_this_workspaces_items(logged_in, user, workspace, subscription):
    other = User.objects.create_user("bob")
    other_source = Source.objects.create(kind="rss", config={}, fetch_key="e" * 64)
    other_subscription = Subscription.objects.create(
        workspace=other.personal_workspace, source=other_source, label="Theirs"
    )
    foreign = add_item(other.personal_workspace, other_subscription, "foreign")
    first = add_item(workspace, subscription, "first")
    second = add_item(workspace, subscription, "second")
    url = reverse("inbox_bulk", kwargs={"slug": workspace.slug})
    response = logged_in.post(url, {"action": "read", "ids": [first.pk, second.pk, foreign.pk]})
    assert response.status_code == 302
    read_ids = set(
        InboxMark.objects.filter(read_at__isnull=False).values_list("item_id", flat=True)
    )
    assert read_ids == {first.pk, second.pk}
    logged_in.post(url, {"action": "dismiss", "ids": [first.pk]})
    assert shown_ids(logged_in.get(inbox_url(workspace))) == [second.pk]
    assert logged_in.post(url, {"action": "explode", "ids": [first.pk]}).status_code == 400


def test_bulk_redirect_keeps_the_filters(logged_in, workspace, subscription):
    item = add_item(workspace, subscription, "x")
    url = reverse("inbox_bulk", kwargs={"slug": workspace.slug})
    data = {"action": "read", "ids": [item.pk], "return_query": "q=exim&page=2"}
    assert logged_in.post(url, data).url == inbox_url(workspace) + "?q=exim&page=2"


def test_preview_shows_sanitized_html_marks_read_and_offers_the_original(
    logged_in, user, workspace, subscription
):
    item = add_item(
        workspace, subscription, "x", html="<p>Body <b>text</b></p>", link="https://example.org/a"
    )
    response = logged_in.get(item_url("inbox_preview", workspace, item), **HTMX)
    body = response.content.decode()
    assert "<p>Body <b>text</b></p>" in body
    assert 'href="https://example.org/a"' in body
    assert InboxMark.objects.get(user=user, item=item).read_at is not None


def test_preview_hides_a_javascript_link(logged_in, workspace, subscription):
    item = add_item(workspace, subscription, "x", link="javascript:alert(1)")
    response = logged_in.get(item_url("inbox_preview", workspace, item), **HTMX)
    assert "javascript:" not in response.content.decode()
    assert "Open original" not in response.content.decode()


def test_preview_without_htmx_is_the_whole_inbox_page(logged_in, workspace, subscription):
    item = add_item(workspace, subscription, "x", title="Exim flaw", html="<p>Details</p>")
    response = logged_in.get(item_url("inbox_preview", workspace, item))
    assert "<p>Details</p>" in response.content.decode()
    assert shown_ids(response) == [item.pk]


def test_inbox_page_has_a_constant_number_of_queries(
    logged_in, workspace, subscription, django_assert_max_num_queries
):
    for n in range(30):
        add_item(
            workspace,
            subscription,
            f"q{n}",
            matched_terms=["a", "b"],
            identifiers=["CVE-2026-0001"],
        )
    InstanceSettings.get()  # the row exists on a running instance
    # The first request also records the session in allauth's session list (once per session).
    logged_in.get(inbox_url(workspace))
    # One of these reads the instance's second-factor switch, two its collections switch (the
    # list's "Saved" marks and the navigation) and one records the session's activity (on every
    # signed-in request), and one reads the badge facts of the whole page
    # and one the page's recent items for the "also reported by" grouping.
    with django_assert_max_num_queries(15):
        assert logged_in.get(inbox_url(workspace)).status_code == 200


@pytest.mark.usefixtures("digests_on")
def test_inbox_page_has_a_constant_number_of_queries_with_digests_on(
    logged_in, workspace, subscription, django_assert_max_num_queries
):
    for n in range(30):
        add_item(
            workspace,
            subscription,
            f"q{n}",
            matched_terms=["a", "b"],
            identifiers=["CVE-2026-0001"],
        )
    logged_in.get(inbox_url(workspace))
    # The 15 above, plus 2 for the collections switch being on, 1 for the owner/admin rule of
    # the Digests entry and 2 for the navigation badges (drafts waiting, failing sources).
    with django_assert_max_num_queries(20):
        assert logged_in.get(inbox_url(workspace)).status_code == 200


def test_the_page_shows_chips_source_score_and_the_unread_marker(
    logged_in, workspace, subscription
):
    add_item(workspace, subscription, "x", title="Exim flaw", matched_terms=["exim", "rce"])
    body = logged_in.get(inbox_url(workspace)).content.decode()
    assert "Exim flaw" in body
    assert 'class="chip">exim<' in body
    assert "Wire" in body
    assert "item unread" in body


def test_navigation_lists_the_inbox_first(logged_in, workspace):
    body = logged_in.get(f"/w/{workspace.slug}/").content.decode()
    nav = body[body.index('<nav class="main"') :]
    assert nav.index("Inbox") < nav.index("Sources")


def test_fragment_or_page_responses_vary_on_the_htmx_header(logged_in, workspace, subscription):
    item = add_item(workspace, subscription, "x")
    assert "HX-Request" in logged_in.get(inbox_url(workspace))["Vary"]
    assert "HX-Request" in logged_in.get(item_url("inbox_preview", workspace, item))["Vary"]
    assert "HX-Request" in logged_in.get(item_url("inbox_preview", workspace, item), **HTMX)["Vary"]


def test_a_hostile_title_is_escaped_in_the_list_and_the_preview(logged_in, workspace, subscription):
    hostile = "<script>alert(1)</script>"
    item = add_item(workspace, subscription, "x", title=hostile)
    pages = [
        logged_in.get(inbox_url(workspace)),
        logged_in.get(item_url("inbox_preview", workspace, item), **HTMX),
        logged_in.get(item_url("inbox_preview", workspace, item)),
    ]
    for response in pages:
        body = response.content.decode()
        assert hostile not in body
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body


def add_facts(identifier, **fields):
    return VulnerabilityInfo.objects.create(identifier=identifier, **fields)


def test_rss_article_mentioning_a_kev_cve_shows_actively_exploited(
    logged_in, workspace, subscription
):
    add_facts("CVE-2026-1111", kev_added_on=NOW.date())
    add_item(workspace, subscription, "x", identifiers=["CVE-2026-1111"])
    add_item(workspace, subscription, "y", identifiers=["CVE-2026-2222"])
    body = logged_in.get(inbox_url(workspace)).content.decode()
    assert body.count("Actively exploited") == 1
    assert "In the CISA KEV catalog" in body


def test_severity_badge_from_nvd_or_github(logged_in, workspace, subscription):
    add_facts("CVE-2026-1111", nvd_severity="critical", github_severity="low")
    add_facts("GHSA-cccc-ffff-gggg", github_severity="high")
    add_item(workspace, subscription, "x", identifiers=["CVE-2026-1111"])
    add_item(workspace, subscription, "y", identifiers=["GHSA-cccc-ffff-gggg"])
    body = logged_in.get(inbox_url(workspace)).content.decode()
    assert "severity-critical" in body
    assert "severity-high" in body
    assert "severity-low" not in body


def test_score_shown_includes_the_bonus(logged_in, workspace, subscription):
    add_item(workspace, subscription, "x", score=2, signal_bonus=10)
    body = logged_in.get(inbox_url(workspace)).content.decode()
    assert '<span class="score">12</span>' in body


def test_badges_sit_in_their_own_labelled_list_before_the_matched_terms(
    logged_in, workspace, subscription
):
    add_facts("CVE-2026-1111", nvd_severity="high")
    add_item(workspace, subscription, "x", identifiers=["CVE-2026-1111"], matched_terms=["term"])
    body = logged_in.get(inbox_url(workspace)).content.decode()
    signals_list = body.index('aria-label="Signals"')
    terms_list = body.index('aria-label="Matched terms"')
    assert signals_list < body.index(">High</li>") < terms_list < body.index(">term</li>")


def test_an_item_without_signals_has_no_signals_list(logged_in, workspace, subscription):
    add_item(workspace, subscription, "x")
    body = logged_in.get(inbox_url(workspace)).content.decode()
    assert 'aria-label="Signals"' not in body


def test_preview_shows_the_shown_score_and_the_badges(logged_in, workspace, subscription):
    add_facts("CVE-2026-1111", nvd_severity="critical")
    item = add_item(
        workspace, subscription, "x", score=2, signal_bonus=5, identifiers=["CVE-2026-1111"]
    )
    response = logged_in.get(item_url("inbox_preview", workspace, item), **HTMX)
    body = response.content.decode()
    assert "score 7" in body
    assert ">Critical</li>" in body


def test_the_subtitle_follows_the_chosen_order(logged_in, workspace):
    newest = logged_in.get(inbox_url(workspace)).content.decode()
    priority = logged_in.get(inbox_url(workspace, order="priority")).content.decode()
    assert "wordlists, newest first." in newest
    assert "wordlists, highest priority first." in priority


def test_priority_order_puts_kev_first_then_newest(logged_in, workspace, subscription):
    old = add_item(workspace, subscription, "old", score=1, signal_bonus=10)
    new = add_item(workspace, subscription, "new", score=1, published_at=NOW + timedelta(hours=1))
    newer = add_item(
        workspace, subscription, "newer", score=1, published_at=NOW + timedelta(hours=2)
    )
    by_priority = logged_in.get(inbox_url(workspace, order="priority"))
    assert shown_ids(by_priority) == [old.pk, newer.pk, new.pk]
    default = logged_in.get(inbox_url(workspace))
    assert shown_ids(default) == [newer.pk, new.pk, old.pk]


def test_htmx_row_keeps_its_badges(logged_in, workspace, subscription):
    add_facts("CVE-2026-1111", kev_added_on=NOW.date(), nvd_severity="high")
    item = add_item(workspace, subscription, "x", identifiers=["CVE-2026-1111"])
    response = logged_in.post(item_url("inbox_read", workspace, item), **HTMX)
    body = response.content.decode()
    assert "Actively exploited" in body
    assert "severity-high" in body


def test_preview_shows_the_kev_date_and_ransomware_note(logged_in, workspace, subscription):
    add_facts("CVE-2026-1111", kev_added_on=NOW.date(), kev_ransomware=True)
    item = add_item(workspace, subscription, "x", identifiers=["CVE-2026-1111"])
    body = logged_in.get(item_url("inbox_preview", workspace, item), **HTMX).content.decode()
    assert "Added to the CISA KEV catalog on" in body
    assert "Known ransomware campaign use" in body
