from datetime import UTC, datetime

import pytest
from django.urls import reverse

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article
from rssphaser.core import throttle
from rssphaser.core.hashing import sha256_hex
from rssphaser.core.models import Event
from rssphaser.library import by_link
from rssphaser.library.models import Collection, SavedArticle
from rssphaser.sources.adapters.common import MAX_TEXT_LENGTH
from rssphaser.sources.http import FetchTimeoutError, HttpResult, SafeHttpClient
from rssphaser.sources.models import Source
from rssphaser.sources.scheduler import Runner

pytestmark = pytest.mark.usefixtures("collections_on")

PAGE = """<html><head><title>Plain title</title>
<meta property="og:title" content="Advisory 2026-0042">
<meta name="description" content="Plain  description">
<meta property="og:description" content="Patch <b>mail</b> relays today &amp; test">
</head><body>x</body></html>"""
URL = "https://Example.org/advisory/2026-0042?utm_source=feed"


class FakeClient:
    """Stands in for SafeHttpClient: answers with a canned result or raises, and counts calls."""

    def __init__(self, result=None, error=None):
        self.result = result
        self.error = error
        self.calls = []

    def get(self, url, **options):
        self.calls.append(url)
        if self.error is not None:
            raise self.error
        return self.result


def answer(body=PAGE, *, status=200, content_type="text/html; charset=utf-8"):
    data = body.encode() if isinstance(body, str) else body
    return HttpResult(status, {"content-type": content_type}, data, URL)


@pytest.fixture
def user(db):
    return User.objects.create_user("alice")


@pytest.fixture
def workspace(user):
    return user.personal_workspace


@pytest.fixture
def collection(workspace):
    return Collection.objects.create(workspace=workspace, name="Reading")


def add_url(workspace, collection):
    return reverse("collection_add_link", kwargs={"slug": workspace.slug, "pk": collection.pk})


def use_client(monkeypatch, client):
    monkeypatch.setattr(by_link, "make_client", lambda: client)
    return client


def test_adds_page_with_title_and_summary(monkeypatch):
    client = FakeClient(answer())

    article = by_link.article_for_link(URL, http=client)

    assert article.title == "Advisory 2026-0042"
    assert article.text == "Patch <b>mail</b> relays today & test"
    assert article.html == "<p>Patch &lt;b&gt;mail&lt;/b&gt; relays today &amp; test</p>"
    assert article.link == URL
    assert article.source == by_link.link_source()
    assert article.dedup_id == sha256_hex("https://example.org/advisory/2026-0042")
    assert client.calls == [URL]


def test_title_tag_and_description_meta_are_the_fallbacks():
    page = "<title> Only  a\n title </title><meta name='description' content='Just this'>"

    article = by_link.article_for_link(URL, http=FakeClient(answer(page)))

    assert article.title == "Only a title"
    assert article.text == "Just this"


def test_huge_description_is_cut_to_the_text_limit():
    huge = "x" * (MAX_TEXT_LENGTH + 5000)
    page = f"<title>T</title><meta name='description' content='{huge}'>"

    article = by_link.article_for_link(URL, http=FakeClient(answer(page)))

    assert len(article.text) == MAX_TEXT_LENGTH
    assert len(article.html) < MAX_TEXT_LENGTH + 100  # the text in one paragraph


def test_page_without_title_uses_the_url():
    article = by_link.article_for_link(URL, http=FakeClient(answer("<p>hi</p>")))

    assert article.title == URL
    assert article.text == ""
    assert article.html == ""


def test_existing_link_reused_without_fetch():
    first = by_link.article_for_link(URL, http=FakeClient(answer()))
    client = FakeClient(error=AssertionError("must not fetch"))

    again = by_link.article_for_link("https://example.org/advisory/2026-0042", http=client)

    assert again.pk == first.pk
    assert client.calls == []


def test_non_html_saved_with_url_title():
    client = FakeClient(answer(b"%PDF", content_type="application/pdf"))

    article = by_link.article_for_link(URL, http=client)

    assert article.title == URL
    assert article.text == ""
    assert article.html == ""


@pytest.mark.parametrize("status", [404, 500, 301])
def test_error_status_shown(status):
    with pytest.raises(by_link.LinkError, match=str(status)):
        by_link.article_for_link(URL, http=FakeClient(answer(status=status)))
    assert Article.objects.count() == 0


def test_fetch_error_shown_with_host_only():
    error = FetchTimeoutError("example.org: timed out")

    with pytest.raises(by_link.LinkError) as raised:
        by_link.article_for_link(URL, http=FakeClient(error=error))

    assert "example.org: timed out" in str(raised.value)
    assert "advisory" not in str(raised.value)


def test_private_address_refused():
    http = SafeHttpClient(resolver=lambda *args, **kwargs: [(2, 1, 6, "", ("127.0.0.1", 80))])

    with pytest.raises(by_link.LinkError):
        by_link.article_for_link("http://localhost/secret/path", http=http)
    assert Article.objects.count() == 0


@pytest.mark.parametrize(
    "address",
    ["ftp://example.org/file", "javascript:alert(1)", "example.org", "", "http://u:p@example.org/"],
)
def test_non_http_scheme_refused(address):
    client = FakeClient(answer())

    with pytest.raises(by_link.LinkError):
        by_link.article_for_link(address, http=client)
    assert client.calls == []


def test_link_source_is_created_once_and_never_polled(db):
    source = by_link.link_source()

    assert by_link.link_source().pk == source.pk
    assert (source.kind, source.config) == ("link", {})
    assert source.fetch_key == sha256_hex("added-by-link")
    runner = Runner("host:1", fetch_workers=1, executor=_Recorder())
    assert source.pk not in runner._due_source_ids(datetime(2030, 1, 1, tzinfo=UTC))
    assert Source.objects.filter(pk=source.pk).exists()


class _Recorder:
    def submit(self, *args):
        pass

    def shutdown(self, wait=True):
        pass


def test_view_adds_and_saves_the_article(client, user, workspace, collection, monkeypatch):
    use_client(monkeypatch, FakeClient(answer()))
    client.force_login(user)

    response = client.post(
        add_url(workspace, collection), {"url": URL, "client_note": "For the client"}
    )

    assert response.status_code == 302
    saved = SavedArticle.objects.get(collection=collection)
    assert saved.via == "link"
    assert saved.added_by == user
    assert saved.client_note == "For the client"
    assert saved.source_label == "example.org"
    assert Event.objects.filter(kind="article.saved").count() == 1


def test_view_shows_error_and_keeps_the_address(client, user, workspace, collection, monkeypatch):
    use_client(monkeypatch, FakeClient(answer(status=404)))
    client.force_login(user)

    response = client.post(add_url(workspace, collection), {"url": URL})

    assert response.status_code == 200
    assert "The page answered with status 404." in response.content.decode()
    assert f'value="{URL}"' in response.content.decode()
    assert SavedArticle.objects.count() == 0


def test_view_adding_a_removed_link_again_brings_it_back(
    client, user, workspace, collection, monkeypatch
):
    use_client(monkeypatch, FakeClient(answer()))
    client.force_login(user)
    client.post(add_url(workspace, collection), {"url": URL})
    SavedArticle.objects.update(removed_at=datetime(2026, 12, 8, tzinfo=UTC))

    client.post(add_url(workspace, collection), {"url": URL})

    assert SavedArticle.objects.get().removed_at is None


def test_viewer_cannot_add_and_form_is_hidden(client, user, workspace, collection):
    from rssphaser.library.models import CollectionShare

    other = User.objects.create_user("bob")
    CollectionShare.objects.create(collection=collection, user=other, role="viewer")
    client.force_login(other)

    own = other.personal_workspace  # a sharee reaches the collection through their own workspace
    page = client.get(reverse("collection_detail", args=[own.slug, collection.pk]))

    assert page.status_code == 200
    assert "Add an article by link" not in page.content.decode()
    assert client.post(add_url(own, collection), {"url": URL}).status_code == 404


def test_editor_sees_the_form(client, user, workspace, collection):
    client.force_login(user)

    page = client.get(reverse("collection_detail", args=[workspace.slug, collection.pk]))

    assert "Add an article by link" in page.content.decode()


def test_add_by_link_throttled(client, user, workspace, collection, monkeypatch):
    use_client(monkeypatch, FakeClient(answer()))
    client.force_login(user)
    for _ in range(throttle.ADD_BY_LINK.limit):
        assert client.post(add_url(workspace, collection), {"url": URL}).status_code == 302

    response = client.post(add_url(workspace, collection), {"url": URL})

    assert response.status_code == 429
    assert throttle.ADD_BY_LINK.window_seconds <= throttle.LONGEST_WINDOW_SECONDS
