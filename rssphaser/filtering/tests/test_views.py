import re
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.articles.models import RecentItem
from rssphaser.filtering.models import Keyword, KeywordList
from rssphaser.filtering.services import ensure_general_list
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


@pytest.fixture
def wordlist(workspace):
    return KeywordList.objects.create(workspace=workspace, name="Linux")


def url(name, workspace, *args):
    return reverse(name, args=[workspace.slug, *args])


def test_list_page_shows_term_and_usage_counts(logged_in, workspace, wordlist):
    Keyword.objects.create(keyword_list=wordlist, term="exim")
    Keyword.objects.create(keyword_list=wordlist, term="sudo")
    for key in ("a", "b"):
        source = Source.objects.create(kind="rss", config={}, fetch_key=key * 64)
        subscription = Subscription.objects.create(workspace=workspace, source=source, label="W")
        subscription.keyword_lists.add(wordlist)
    empty = KeywordList.objects.create(workspace=workspace, name="Empty")

    response = logged_in.get(url("wordlist_list", workspace))

    assert response.status_code == 200
    counts = {r.pk: (r.term_count, r.used_by_count) for r in response.context["wordlists"]}
    assert counts[wordlist.pk] == (2, 2)
    assert counts[empty.pk] == (0, 0)


def test_create_list(logged_in, workspace):
    response = logged_in.post(url("wordlist_list", workspace), {"name": "  Kernel  "})

    created = KeywordList.objects.get(workspace=workspace, name="Kernel")
    assert response.status_code == 302
    assert response.url == url("wordlist_detail", workspace, created.pk)


@pytest.mark.parametrize("duplicate", ["Linux", "linux", "LINUX ", "ＬＩＮＵＸ"])
def test_duplicate_name_is_a_form_error(logged_in, workspace, wordlist, duplicate):
    response = logged_in.post(url("wordlist_list", workspace), {"name": duplicate})

    assert response.status_code == 200
    assert "name" in response.context["form"].errors
    assert KeywordList.objects.filter(workspace=workspace, name__iexact=wordlist.name).count() == 1


def test_rename_to_an_existing_name_is_a_form_error(logged_in, workspace, wordlist):
    other = KeywordList.objects.create(workspace=workspace, name="Other")

    response = logged_in.post(url("wordlist_rename", workspace, other.pk), {"name": "linux"})

    assert response.status_code == 200
    assert "name" in response.context["rename_form"].errors


def test_rename_keeps_own_name_in_other_case(logged_in, workspace, wordlist):
    response = logged_in.post(url("wordlist_rename", workspace, wordlist.pk), {"name": "LINUX"})

    wordlist.refresh_from_db()
    assert response.status_code == 302
    assert wordlist.name == "LINUX"


# "ﷺ" is one character that NFKC expands to eighteen, so six of them make a 108-character key.
EXPANDING_NAME = "ﷺ" * 6


def test_name_whose_key_is_too_long_is_a_form_error(logged_in, workspace, wordlist):
    created = logged_in.post(url("wordlist_list", workspace), {"name": EXPANDING_NAME})
    renamed = logged_in.post(
        url("wordlist_rename", workspace, wordlist.pk), {"name": EXPANDING_NAME}
    )

    assert "name" in created.context["form"].errors
    assert "name" in renamed.context["rename_form"].errors
    assert set(KeywordList.objects.values_list("name", flat=True)) == {"General", "Linux"}


def test_general_list_cannot_be_renamed_or_deleted(logged_in, workspace):
    general = ensure_general_list(workspace)

    renamed = logged_in.post(url("wordlist_rename", workspace, general.pk), {"name": "Mine"})
    deleted = logged_in.post(url("wordlist_delete", workspace, general.pk))

    general.refresh_from_db()
    assert renamed.status_code in (200, 302) and general.name == "General"
    assert deleted.status_code == 302
    assert KeywordList.objects.filter(pk=general.pk).exists()


def test_detail_page_lists_terms(logged_in, workspace, wordlist):
    Keyword.objects.create(keyword_list=wordlist, term="exim", weight=3)

    response = logged_in.get(url("wordlist_detail", workspace, wordlist.pk))

    assert response.status_code == 200
    assert "exim" in response.content.decode()


def test_add_term(logged_in, workspace, wordlist):
    data = {"term": " Exim ", "mode": "word", "kind": "include", "weight": "3"}

    response = logged_in.post(url("wordlist_term_add", workspace, wordlist.pk), data)

    keyword = wordlist.keywords.get()
    assert response.status_code == 302
    assert (keyword.term, keyword.weight, keyword.kind) == ("Exim", 3, "include")


def test_add_invalid_term_saves_nothing_and_reports(logged_in, workspace, wordlist):
    data = {"term": "!!!", "mode": "word", "kind": "include", "weight": "1"}

    response = logged_in.post(url("wordlist_term_add", workspace, wordlist.pk), data, **HTMX)

    assert response.status_code == 200
    assert "at least one letter or digit" in response.content.decode()
    assert not wordlist.keywords.exists()


def test_failed_htmx_add_keeps_what_was_typed(logged_in, workspace, wordlist):
    data = {"term": "!!!", "mode": "contains", "kind": "exclude", "weight": "4"}

    response = logged_in.post(url("wordlist_term_add", workspace, wordlist.pk), data, **HTMX)

    html = response.content.decode()
    add_row = html[html.index('id="term-new-term"') :]
    assert add_row.startswith('id="term-new-term" name="term" form="form-new" value="!!!"')
    assert re.search(r'id="term-new-mode".*?<option value="contains" selected>', add_row, re.S)
    assert re.search(r'id="term-new-kind".*?<option value="exclude" selected>', add_row, re.S)
    assert 'id="term-new-weight" name="weight" form="form-new" value="4"' in add_row


def test_htmx_add_returns_only_the_terms_partial(logged_in, workspace, wordlist):
    data = {"term": "exim", "mode": "word", "kind": "include", "weight": "1"}

    response = logged_in.post(url("wordlist_term_add", workspace, wordlist.pk), data, **HTMX)

    html = response.content.decode()
    assert response.status_code == 200
    assert 'id="terms"' in html and "exim" in html
    assert "<html" not in html


def test_edit_term(logged_in, workspace, wordlist):
    keyword = Keyword.objects.create(keyword_list=wordlist, term="exim")
    data = {"action": "save", "term": "exim4", "mode": "contains", "kind": "exclude", "weight": "5"}

    logged_in.post(url("wordlist_term", workspace, wordlist.pk, keyword.pk), data)

    keyword.refresh_from_db()
    assert (keyword.term, keyword.mode, keyword.kind, keyword.weight) == (
        "exim4",
        "contains",
        "exclude",
        5,
    )


def test_toggle_term(logged_in, workspace, wordlist):
    keyword = Keyword.objects.create(keyword_list=wordlist, term="exim")

    logged_in.post(url("wordlist_term", workspace, wordlist.pk, keyword.pk), {"action": "toggle"})
    keyword.refresh_from_db()
    assert keyword.enabled is False

    logged_in.post(
        url("wordlist_term", workspace, wordlist.pk, keyword.pk), {"action": "toggle"}, **HTMX
    )
    keyword.refresh_from_db()
    assert keyword.enabled is True


def test_delete_term(logged_in, workspace, wordlist):
    keyword = Keyword.objects.create(keyword_list=wordlist, term="exim")

    response = logged_in.post(
        url("wordlist_term", workspace, wordlist.pk, keyword.pk), {"action": "delete"}, **HTMX
    )

    assert response.status_code == 200
    assert not wordlist.keywords.exists()


def test_unknown_term_action_is_a_bad_request(logged_in, workspace, wordlist):
    keyword = Keyword.objects.create(keyword_list=wordlist, term="exim")

    response = logged_in.post(
        url("wordlist_term", workspace, wordlist.pk, keyword.pk), {"action": "explode"}
    )

    assert response.status_code == 400


def test_term_changes_need_post(logged_in, workspace, wordlist):
    keyword = Keyword.objects.create(keyword_list=wordlist, term="exim")

    response = logged_in.get(url("wordlist_term", workspace, wordlist.pk, keyword.pk))

    assert response.status_code == 405


def test_bulk_paste_saves_valid_lines_and_reports_rejected(logged_in, workspace, wordlist):
    pasted = "openssh:2\n\n!!!\nglibc\nsystemd:99\n"
    data = {"lines": pasted, "mode": "word", "kind": "include"}

    response = logged_in.post(
        url("wordlist_term_bulk", workspace, wordlist.pk), data, follow=True, **HTMX
    )

    html = response.content.decode()
    saved = {(k.term, k.weight) for k in wordlist.keywords.all()}
    assert saved == {("openssh", 2), ("glibc", 1)}
    assert "!!!" in html and "systemd:99" in html
    assert "Saved 2 terms" in html


@pytest.mark.parametrize(
    ("pasted", "expected"),
    [("glibc\n!!!", "Skipped 1 line: !!!"), ("!!!\n???", "Skipped 2 lines: !!!")],
)
def test_bulk_paste_counts_skipped_lines_in_words(logged_in, workspace, wordlist, pasted, expected):
    data = {"lines": pasted, "mode": "word", "kind": "include"}

    response = logged_in.post(url("wordlist_term_bulk", workspace, wordlist.pk), data, **HTMX)

    assert expected in response.content.decode()


def test_bulk_paste_without_htmx_redirects_with_a_message(logged_in, workspace, wordlist):
    data = {"lines": "glibc\n!!!", "mode": "contains", "kind": "exclude"}

    response = logged_in.post(url("wordlist_term_bulk", workspace, wordlist.pk), data)

    keyword = wordlist.keywords.get()
    assert response.status_code == 302
    assert (keyword.mode, keyword.kind) == ("contains", "exclude")


def test_delete_page_lists_usage_and_confirming_detaches(logged_in, workspace, wordlist):
    source = Source.objects.create(kind="rss", config={}, fetch_key="b" * 64)
    subscription = Subscription.objects.create(workspace=workspace, source=source, label="Wire")
    subscription.keyword_lists.add(wordlist)

    page = logged_in.get(url("wordlist_delete", workspace, wordlist.pk))
    assert page.status_code == 200 and "Wire" in page.content.decode()
    assert KeywordList.objects.filter(pk=wordlist.pk).exists()  # GET never deletes

    response = logged_in.post(url("wordlist_delete", workspace, wordlist.pk))

    assert response.status_code == 302
    assert not KeywordList.objects.filter(pk=wordlist.pk).exists()
    assert Subscription.objects.filter(pk=subscription.pk).exists()
    assert subscription.keyword_lists.count() == 0


def add_recent_item(source, title, *, excerpt="", age=timedelta(hours=1), link=""):
    return RecentItem.objects.create(
        source=source,
        dedup_id=title,
        title=title,
        excerpt=excerpt,
        link=link,
        fetched_at=timezone.now() - age,
    )


def test_preview_counts_recent_items_of_subscribed_sources(logged_in, workspace, wordlist):
    Keyword.objects.create(keyword_list=wordlist, term="exim", weight=3)
    Keyword.objects.create(keyword_list=wordlist, term="webinar", kind="exclude")
    subscribed = Source.objects.create(kind="rss", config={}, fetch_key="c" * 64)
    unsubscribed = Source.objects.create(kind="rss", config={}, fetch_key="d" * 64)
    Subscription.objects.create(workspace=workspace, source=subscribed, label="Wire")
    add_recent_item(subscribed, "Exim flaw", link="https://example.com/a")
    add_recent_item(subscribed, "Exim webinar")
    add_recent_item(subscribed, "Unrelated")
    add_recent_item(subscribed, "Old exim", age=timedelta(days=8))
    add_recent_item(unsubscribed, "Exim elsewhere")

    response = logged_in.get(url("wordlist_test", workspace, wordlist.pk), **HTMX)

    result = response.context["result"]
    html = response.content.decode()
    assert (result.matched, result.examined) == (1, 3)
    assert [sample.title for sample in result.samples] == ["Exim flaw"]
    assert result.samples[0].terms == ("exim",)
    assert "Exim flaw" in html and "<html" not in html


def test_preview_shows_at_most_twenty_samples_and_only_safe_links(logged_in, workspace, wordlist):
    Keyword.objects.create(keyword_list=wordlist, term="exim")
    source = Source.objects.create(kind="rss", config={}, fetch_key="e" * 64)
    Subscription.objects.create(workspace=workspace, source=source, label="Wire")
    for n in range(25):
        add_recent_item(source, f"exim {n}", link="javascript:alert(1)")

    response = logged_in.get(url("wordlist_test", workspace, wordlist.pk), **HTMX)

    result = response.context["result"]
    assert (result.matched, len(result.samples)) == (25, 20)
    assert "javascript:" not in response.content.decode()


def test_preview_without_htmx_renders_the_full_page(logged_in, workspace, wordlist):
    response = logged_in.get(url("wordlist_test", workspace, wordlist.pk))

    assert response.status_code == 200
    assert "<html" in response.content.decode()


def test_another_workspaces_list_is_404_everywhere(logged_in, workspace):
    stranger = User.objects.create_user("bob")
    foreign = KeywordList.objects.create(workspace=stranger.personal_workspace, name="Secret")
    keyword = Keyword.objects.create(keyword_list=foreign, term="exim")
    detail_args = (foreign.pk,)

    for name in ("wordlist_detail", "wordlist_delete", "wordlist_test"):
        assert logged_in.get(url(name, workspace, *detail_args)).status_code == 404
    post_targets = [
        ("wordlist_rename", (foreign.pk,), {"name": "x"}),
        ("wordlist_term_add", (foreign.pk,), {"term": "x"}),
        ("wordlist_term_bulk", (foreign.pk,), {"lines": "x"}),
        ("wordlist_term", (foreign.pk, keyword.pk), {"action": "delete"}),
        ("wordlist_delete", (foreign.pk,), {}),
    ]
    for name, args, data in post_targets:
        assert logged_in.post(url(name, workspace, *args), data).status_code == 404
    assert Keyword.objects.filter(pk=keyword.pk).exists()


def test_term_of_another_list_in_the_same_workspace_is_404(logged_in, workspace, wordlist):
    other = KeywordList.objects.create(workspace=workspace, name="Other")
    keyword = Keyword.objects.create(keyword_list=other, term="exim")

    response = logged_in.post(
        url("wordlist_term", workspace, wordlist.pk, keyword.pk), {"action": "delete"}
    )

    assert response.status_code == 404


def test_non_members_and_anonymous_get_404_or_login(client, workspace, wordlist, db):
    stranger = User.objects.create_user("bob")
    client.force_login(stranger)
    assert client.get(url("wordlist_list", workspace)).status_code == 404
    assert client.get(url("wordlist_detail", workspace, wordlist.pk)).status_code == 404
    client.logout()
    response = client.get(url("wordlist_list", workspace))
    assert response.status_code == 302 and "/accounts/login/" in response.url


def test_plain_members_may_edit(client, workspace, wordlist, db):
    member = User.objects.create_user("carol")
    WorkspaceMember.objects.create(workspace=workspace, user=member, role="member")
    client.force_login(member)

    response = client.post(url("wordlist_rename", workspace, wordlist.pk), {"name": "Renamed"})

    wordlist.refresh_from_db()
    assert response.status_code == 302 and wordlist.name == "Renamed"


def test_pages_carry_csp_and_no_inline_script_or_style(logged_in, workspace, wordlist):
    Keyword.objects.create(keyword_list=wordlist, term="exim")
    pages = [
        url("wordlist_list", workspace),
        url("wordlist_detail", workspace, wordlist.pk),
        url("wordlist_delete", workspace, wordlist.pk),
        url("wordlist_test", workspace, wordlist.pk),
    ]
    for page in pages:
        response = logged_in.get(page)
        html = response.content.decode()
        assert "default-src 'self'" in response["Content-Security-Policy"], page
        assert "<style" not in html and " style=" not in html, page
        assert "onclick=" not in html and "<script>" not in html, page


def test_navigation_links_to_wordlists_in_both_menus(logged_in, workspace):
    html = logged_in.get(url("wordlist_list", workspace)).content.decode()

    assert html.count(f'href="{url("wordlist_list", workspace)}"') == 2
