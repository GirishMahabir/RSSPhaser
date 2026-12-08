import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest
from django.core import signing
from django.test import Client
from django.urls import resolve

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article
from rssphaser.core.models import InstanceSettings
from rssphaser.digests import runs, services, unsubscribe
from rssphaser.digests.models import Contact, DigestRecipient, OutboundEmail
from rssphaser.library.models import Collection, SavedArticle
from rssphaser.sources.models import Source

pytestmark = pytest.mark.usefixtures("digests_on")

T0 = datetime(2026, 3, 1, 8, tzinfo=UTC)


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice", email="alice@example.test")


@pytest.fixture
def workspace(owner):
    workspace = owner.personal_workspace
    workspace.brand_name = "Acme Advisory"
    workspace.save()
    return workspace


@pytest.fixture
def collection(workspace):
    return Collection.objects.create(workspace=workspace, name="Reading")


@pytest.fixture
def contacts(workspace):
    return [
        Contact.objects.create(workspace=workspace, name=name, email=f"{name}@example.test")
        for name in ("one", "two")
    ]


@pytest.fixture
def digest(workspace, collection, contacts):
    return services.save_digest(
        workspace,
        name="Weekly security news",
        collections=[collection],
        recipients=contacts,
        schedule="daily",
        send_time=T0.time(),
        weekday=0,
        day_of_month=1,
        time_zone="UTC",
        mode="review",
        subject="News for {contact_name}",
        intro="",
        include_summaries=False,
        reply_to=None,
    )


@pytest.fixture
def recipient(digest):
    return DigestRecipient.objects.get(digest=digest, contact__name="one")


def path_for(recipient):
    return f"/u/{unsubscribe.token_for(recipient)}/"


def test_unsubscribe_page_confirms_then_unsubscribes(recipient):
    client = Client(enforce_csrf_checks=True)
    path = path_for(recipient)

    page = client.get(path)

    assert page.status_code == 200
    content = page.content.decode()
    assert "Acme Advisory" in content
    assert "Weekly security news" in content
    assert "two@example.test" not in content
    assert "one@example.test" not in content
    assert page["Referrer-Policy"] == "no-referrer"
    assert "noindex" in page["X-Robots-Tag"]
    recipient.refresh_from_db()
    assert recipient.unsubscribed_at is None

    done = client.post(path)

    assert done.status_code == 200
    assert "You will no longer receive this digest" in done.content.decode()
    recipient.refresh_from_db()
    assert recipient.unsubscribed_at is not None


def test_second_unsubscribe_keeps_the_first_time(recipient):
    client = Client()
    client.post(path_for(recipient))
    first = DigestRecipient.objects.get(pk=recipient.pk).unsubscribed_at

    client.post(path_for(recipient))

    assert DigestRecipient.objects.get(pk=recipient.pk).unsubscribed_at == first


@pytest.mark.parametrize("content_type", [None, "application/x-www-form-urlencoded"])
def test_one_click_post_unsubscribes_without_csrf(recipient, content_type):
    client = Client(enforce_csrf_checks=True)
    options = {"content_type": content_type} if content_type else {}
    body = {"List-Unsubscribe": "One-Click"}
    if content_type:
        body = "List-Unsubscribe=One-Click"

    response = client.post(path_for(recipient), body, **options)

    assert response.status_code == 200
    assert response.content == b""
    recipient.refresh_from_db()
    assert recipient.unsubscribed_at is not None


def test_one_click_works_with_digests_switched_off(recipient):
    InstanceSettings.objects.update(digests_enabled=False)

    response = Client().post(path_for(recipient), {"List-Unsubscribe": "One-Click"})

    assert response.status_code == 200
    recipient.refresh_from_db()
    assert recipient.unsubscribed_at is not None


def test_unsubscribe_works_with_digests_switched_off(recipient):
    InstanceSettings.objects.update(digests_enabled=False)

    response = Client().post(path_for(recipient))

    assert response.status_code == 200
    recipient.refresh_from_db()
    assert recipient.unsubscribed_at is not None


def test_bad_token_is_404(recipient):
    client = Client()
    unknown = client.get("/nothing-here/")

    for path in ("/u/not-a-token/", path_for(recipient) + "x"):
        for response in (client.get(path), client.post(path)):
            assert response.status_code == 404
            assert response.content == unknown.content
    recipient.refresh_from_db()
    assert recipient.unsubscribed_at is None


def test_url_for_resolves_to_the_view(recipient):
    url = unsubscribe.url_for(recipient)

    match = resolve(urlsplit(url).path)

    assert match.url_name == "digest_unsubscribe"


def test_unsubscribed_recipient_is_skipped_by_future_runs(digest, collection, recipient):
    source = Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)
    article = Article.objects.create(
        source=source, dedup_id="story", title="story", content_hash="b" * 64
    )
    saved = SavedArticle.objects.create(collection=collection, article=article)
    SavedArticle.objects.filter(pk=saved.pk).update(added_at=T0)
    Client().post(path_for(recipient))

    run = runs.freeze(digest, now=T0 + timedelta(days=1))
    runs.approve(run, by=None, request_token=uuid.uuid4(), now=T0 + timedelta(days=2))

    emails = OutboundEmail.objects.filter(run=run)
    assert list(emails.values_list("email", flat=True)) == ["two@example.test"]


def test_bad_tokens_are_throttled(recipient):
    client = Client()

    codes = [client.get("/u/bad-token/").status_code for _ in range(31)]

    assert codes[:30] == [404] * 30
    assert codes[-1] == 429


def test_valid_tokens_are_never_throttled(recipient):
    client = Client()

    codes = [client.get(path_for(recipient)).status_code for _ in range(40)]

    assert set(codes) == {200}


def test_token_of_a_deleted_recipient_is_404(recipient):
    path = path_for(recipient)
    recipient.delete()

    assert Client().get(path).status_code == 404


def test_token_with_another_salt_is_404(recipient):
    token = signing.dumps(recipient.pk, salt="something.else")

    assert Client().get(f"/u/{token}/").status_code == 404


def test_other_methods_are_refused(recipient):
    client = Client()

    assert client.put(path_for(recipient)).status_code == 405
    assert client.head(path_for(recipient)).status_code == 200
    recipient.refresh_from_db()
    assert recipient.unsubscribed_at is None


def test_already_unsubscribed_page_has_no_button(recipient):
    client = Client()
    client.post(path_for(recipient))

    content = client.get(path_for(recipient)).content.decode()

    assert "already unsubscribed" in content
    assert "<button" not in content
