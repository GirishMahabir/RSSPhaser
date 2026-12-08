import uuid
from datetime import UTC, datetime, timedelta

import pytest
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

    token = client.cookies["csrftoken"].value
    done = client.post(path, {"csrfmiddlewaretoken": token})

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


def test_one_click_post_unsubscribes_without_csrf(recipient):
    client = Client(enforce_csrf_checks=True)

    response = client.post(
        path_for(recipient), "List-Unsubscribe=One-Click", content_type="text/plain"
    )

    assert response.status_code == 200
    assert response.content == b""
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

    match = resolve("/" + url.split("/", 3)[3])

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


def test_unsubscribe_is_throttled(recipient):
    client = Client()
    path = path_for(recipient)

    codes = [client.get(path).status_code for _ in range(31)]

    assert codes[:30] == [200] * 30
    assert codes[-1] == 429
