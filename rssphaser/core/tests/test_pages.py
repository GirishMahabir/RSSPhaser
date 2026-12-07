import re

import pytest
from django.urls import reverse


def test_every_response_has_noindex(client, db):
    for path in ("/healthz", "/accounts/login/", "/does-not-exist"):
        assert client.get(path)["X-Robots-Tag"] == "noindex, nofollow"


def test_early_redirects_carry_noindex_too(db, settings):
    from django.test import Client

    settings.SECURE_SSL_REDIRECT = True
    response = Client().get("/accounts/login/")  # new client: middleware reads the setting
    assert response.status_code == 301
    assert response["X-Robots-Tag"] == "noindex, nofollow"


def test_csp_header_is_strict(client, db):
    csp = client.get("/accounts/login/")["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp


def test_home_redirects(client, db, django_user_model):
    assert client.get("/").url.startswith(reverse("account_login"))
    user = django_user_model.objects.create_user("ivy", password="a-long-password-4")
    client.force_login(user)
    assert client.get("/").url == f"/w/{user.personal_workspace.slug}/"


def test_home_recreates_missing_personal_workspace(client, db, django_user_model):
    user = django_user_model.objects.create_user("mia", password="a-long-password-4")
    user.personal_workspace.delete()
    client.force_login(user)
    r = client.get("/")
    assert r.status_code == 302
    assert r.url == f"/w/{django_user_model.objects.get(pk=user.pk).personal_workspace.slug}/"


def test_dashboard_and_isolation(client, db, django_user_model):
    me = django_user_model.objects.create_user("jo")
    other = django_user_model.objects.create_user("kim")
    client.force_login(me)
    r = client.get(f"/w/{me.personal_workspace.slug}/")
    assert r.status_code == 200
    html = r.content.decode()
    assert "Getting started" in html and "Add your first source" in html
    assert "Add starter sources" in html
    assert client.get(f"/w/{other.personal_workspace.slug}/").status_code == 404


def test_dashboard_requires_login(client, db, django_user_model):
    user = django_user_model.objects.create_user("lee")
    r = client.get(f"/w/{user.personal_workspace.slug}/")
    assert r.status_code == 302 and r.url.startswith(reverse("account_login"))


def test_404_uses_project_layout(client, db):
    r = client.get("/does-not-exist")
    assert r.status_code == 404 and b"RSSPhaser" in r.content
    assert b"css/app.css" in r.content


def test_layout_loads_htmx_with_safe_config(client, db):
    html = client.get("/accounts/login/").content.decode()
    assert "vendor/htmx-2.0.11.min.js" in html and "defer" in html
    assert '"allowEval":false' in html and '"allowScriptTags":false' in html


def test_login_page_renders_in_project_layout(client, db):
    html = client.get("/accounts/login/").content.decode()
    assert 'class="skip-link"' in html and "<main" in html


def test_sign_out_is_a_post_form(client, db, django_user_model):
    user = django_user_model.objects.create_user("max")
    client.force_login(user)
    html = client.get(f"/w/{user.personal_workspace.slug}/").content.decode()
    assert 'method="post"' in html and reverse("account_logout") in html
    assert 'href="' + reverse("account_logout") not in html


def test_messages_are_rendered(client, db, django_user_model):
    user = django_user_model.objects.create_user("nia")
    client.force_login(user)
    r = client.post(reverse("account_logout"), follow=True)
    assert b'class="flash success"' in r.content


def test_workspace_switcher_only_with_two_workspaces(client, db, django_user_model):
    from rssphaser.accounts.models import Workspace, WorkspaceMember

    user = django_user_model.objects.create_user("oli")
    client.force_login(user)
    url = f"/w/{user.personal_workspace.slug}/"
    assert b'class="switcher"' not in client.get(url).content
    team = Workspace.objects.create(name="Team", slug="team-x", kind=Workspace.Kind.TEAM)
    WorkspaceMember.objects.create(workspace=team, user=user, role="member")
    content = client.get(url).content.decode()
    assert 'class="switcher"' in content
    assert '<a href="/w/team-x/">Team</a>' in content


def test_project_static_files_are_discoverable():
    from django.contrib.staticfiles import finders

    assert finders.find("css/app.css")
    assert finders.find("vendor/htmx-2.0.11.min.js")


MAIN_NAV = re.compile(r'<nav class="main".*?</nav>', re.DOTALL)
ACTIVE_LINK = re.compile(r'<a [^>]*aria-current="page"[^>]*>([^<]*)</a>')


@pytest.mark.parametrize(
    ("page", "section"),
    [
        ("workspace_dashboard", "Overview"),
        ("inbox", "Inbox"),
        ("source_list", "Sources"),
        ("source_new", "Sources"),
        ("source_detail", "Sources"),
        ("source_unsubscribe", "Sources"),
        ("wordlist_list", "Wordlists"),
        ("wordlist_detail", "Wordlists"),
        ("wordlist_delete", "Wordlists"),
        ("feed_settings", "Feed links"),
    ],
)
def test_navigation_marks_the_current_section(client, db, django_user_model, page, section):
    from rssphaser.filtering.models import KeywordList
    from rssphaser.sources.models import Source, Subscription

    user = django_user_model.objects.create_user("una")
    client.force_login(user)
    workspace = user.personal_workspace
    source = Source.objects.create(kind="rss", config={"url": "https://e.org/f"}, fetch_key="a")
    subscription = Subscription.objects.create(workspace=workspace, source=source, label="F")
    wordlist = KeywordList.objects.create(workspace=workspace, name="Linux")
    args = {
        "workspace_dashboard": [workspace.slug],
        "inbox": [workspace.slug],
        "source_list": [workspace.slug],
        "source_new": [workspace.slug],
        "source_detail": [workspace.slug, subscription.pk],
        "source_unsubscribe": [workspace.slug, subscription.pk],
        "wordlist_list": [workspace.slug],
        "wordlist_detail": [workspace.slug, wordlist.pk],
        "wordlist_delete": [workspace.slug, wordlist.pk],
        "feed_settings": [],
    }[page]

    content = client.get(reverse(page, args=args)).content.decode()

    navigation = "".join(MAIN_NAV.findall(content))
    assert set(ACTIVE_LINK.findall(navigation)) == {section}
