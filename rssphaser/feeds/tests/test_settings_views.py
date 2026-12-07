import pytest
from django.urls import reverse

from rssphaser.accounts.models import User, WorkspaceMember
from rssphaser.feeds import services
from rssphaser.feeds.models import FeedLink

URL = "/settings/feeds/"


@pytest.fixture
def user(db):
    return User.objects.create_user("alice")


@pytest.fixture
def logged_in(client, user):
    client.force_login(user)
    return client


def test_page_needs_login(client, db):
    assert client.get(URL).status_code == 302


def test_create_redirects_and_shows_the_url_exactly_once(logged_in, user, settings):
    settings.PUBLIC_BASE_URL = "https://news.example.org/"
    workspace = user.personal_workspace
    response = logged_in.post(URL, {"workspace": workspace.pk, "label": "Phone reader"})
    assert response.status_code == 302
    assert response.url == URL
    link = FeedLink.objects.get(user=user)
    first = logged_in.get(URL)
    body = first.content.decode()
    assert "https://news.example.org/f/" in body
    token = body.split("https://news.example.org/f/")[1].split("/rss.xml")[0]
    assert services.resolve(token) == link
    assert "no-cache" in first["Cache-Control"] or "no-store" in first["Cache-Control"]
    second = logged_in.get(URL).content.decode()
    assert "Phone reader" in second
    assert token not in second
    assert FeedLink.objects.count() == 1  # reloading creates nothing


def test_the_page_only_takes_get_and_post(logged_in):
    assert logged_in.put(URL).status_code == 405


def test_create_rejects_a_workspace_the_user_is_not_in(logged_in, user):
    other = User.objects.create_user("bob")
    response = logged_in.post(URL, {"workspace": other.personal_workspace.pk, "label": "x"})
    assert response.status_code == 200
    assert not FeedLink.objects.exists()


def test_create_needs_a_label(logged_in, user):
    logged_in.post(URL, {"workspace": user.personal_workspace.pk, "label": " "})
    assert not FeedLink.objects.exists()


def test_page_lists_only_my_links_in_my_workspaces(logged_in, user):
    other = User.objects.create_user("bob")
    services.create_feed_link(user, user.personal_workspace, "Mine")
    services.create_feed_link(other, other.personal_workspace, "Theirs")
    body = logged_in.get(URL).content.decode()
    assert "Mine" in body
    assert "Theirs" not in body


def test_revoke_is_post_and_stops_the_link(logged_in, user):
    link, token = services.create_feed_link(user, user.personal_workspace, "Mine")
    url = reverse("feed_link_revoke", kwargs={"pk": link.pk})
    assert logged_in.get(url).status_code == 405
    assert logged_in.post(url).status_code == 302
    assert services.resolve(token) is None


def test_cannot_revoke_someone_elses_link(logged_in, user):
    other = User.objects.create_user("bob")
    link, token = services.create_feed_link(other, other.personal_workspace, "Theirs")
    assert logged_in.post(reverse("feed_link_revoke", kwargs={"pk": link.pk})).status_code == 404
    assert services.resolve(token) is not None


def test_a_member_can_make_a_link_for_a_shared_workspace(logged_in, user):
    owner = User.objects.create_user("bob")
    WorkspaceMember.objects.create(workspace=owner.personal_workspace, user=user)
    logged_in.post(URL, {"workspace": owner.personal_workspace.pk, "label": "Shared"})
    assert FeedLink.objects.get().workspace == owner.personal_workspace


def test_a_deactivated_user_or_removed_member_loses_the_feed(user):
    other = User.objects.create_user("bob")
    workspace = other.personal_workspace
    member = WorkspaceMember.objects.create(workspace=workspace, user=user)
    link, token = services.create_feed_link(user, workspace, "Shared")
    assert services.resolve(token) == link
    member.delete()
    assert services.resolve(token) is None
    WorkspaceMember.objects.create(workspace=workspace, user=user)
    assert services.resolve(token) == link
    user.is_active = False
    user.save()
    assert services.resolve(token) is None


def test_the_feed_view_answers_404_for_a_removed_member(client, user):
    other = User.objects.create_user("bob")
    member = WorkspaceMember.objects.create(workspace=other.personal_workspace, user=user)
    _link, token = services.create_feed_link(user, other.personal_workspace, "Shared")
    assert client.get(f"/f/{token}/rss.xml").status_code == 200
    member.delete()
    assert client.get(f"/f/{token}/rss.xml").status_code == 404


def test_links_of_workspaces_the_user_left_are_listed_and_revocable(logged_in, user):
    other = User.objects.create_user("bob")
    member = WorkspaceMember.objects.create(workspace=other.personal_workspace, user=user)
    link, _token = services.create_feed_link(user, other.personal_workspace, "Old team")
    member.delete()
    body = logged_in.get(URL).content.decode()
    assert "Old team" in body
    assert "No longer a member" in body
    logged_in.post(reverse("feed_link_revoke", kwargs={"pk": link.pk}))
    link.refresh_from_db()
    assert link.revoked_at is not None
