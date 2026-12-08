import pytest
from django.urls import reverse

from rssphaser.core.models import InstanceSettings
from rssphaser.filtering.services import ensure_general_list

PASSWORD = "a-long-password-4"


@pytest.fixture
def user(db, django_user_model):
    return django_user_model.objects.create_user("vera", password=PASSWORD)


@pytest.fixture
def workspace(user):
    return user.personal_workspace


def test_v1_paths_redirect_signed_out(client, db):
    login = reverse("account_login")
    for path in ("/sources", "/keywords"):
        response = client.get(path)
        assert response.status_code == 302
        assert response.url == f"{login}?next={path}"
    assert client.get("/login").status_code == 302
    assert client.get("/login").url == login
    assert client.get("/logout").url == reverse("account_logout")


def test_login_path_keeps_the_next_parameter(client, db):
    response = client.get("/login?next=/sources")
    assert response.status_code == 302
    assert response.url == f"{reverse('account_login')}?next=/sources"


def test_v1_paths_redirect_signed_in(client, user, workspace):
    client.force_login(user)
    general = ensure_general_list(workspace)
    sources = client.get("/sources")
    keywords = client.get("/keywords")
    assert (sources.status_code, sources.url) == (
        302,
        reverse("source_list", kwargs={"slug": workspace.slug}),
    )
    assert (keywords.status_code, keywords.url) == (
        302,
        reverse("wordlist_detail", kwargs={"slug": workspace.slug, "pk": general.pk}),
    )
    assert client.get("/login").url == reverse("account_login")
    assert client.get("/logout").url == reverse("account_logout")


def test_signed_out_user_lands_on_v2_page_after_sign_in(client, user, workspace):
    next_url = client.get("/sources").url
    response = client.post(next_url, {"login": "vera", "password": PASSWORD})
    assert response.status_code == 302
    assert response.url == "/sources"
    assert client.get(response.url).url == reverse("source_list", kwargs={"slug": workspace.slug})


def test_logout_path_does_not_sign_out_on_get(client, user):
    client.force_login(user)
    response = client.get("/logout", follow=True)
    assert response.status_code == 200
    assert response.wsgi_request.path == reverse("account_logout")
    assert response.wsgi_request.user.is_authenticated
    assert "_auth_user_id" in client.session


def test_healthz_and_feed_unchanged(client, user):
    assert client.get("/healthz").content == b"ok"
    assert client.get("/feed.xml").status_code == 404
    row = InstanceSettings.get()
    row.legacy_feed_user = user
    row.save()
    assert client.get("/feed.xml").status_code == 200
