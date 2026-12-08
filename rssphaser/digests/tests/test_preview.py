from datetime import datetime

import pytest
from django.core import mail
from django.urls import reverse

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article
from rssphaser.core.audit import AuditAction
from rssphaser.core.models import AuditEntry
from rssphaser.core.throttle import DIGEST_TEST
from rssphaser.digests import services
from rssphaser.digests.models import Contact
from rssphaser.library.models import Collection, SavedArticle
from rssphaser.sources.models import Source

pytestmark = pytest.mark.usefixtures("digests_on")


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice", email="alice@example.test", display_name="Alice A")


@pytest.fixture
def workspace(owner):
    return owner.personal_workspace


@pytest.fixture
def digest(workspace):
    collection = Collection.objects.create(workspace=workspace, name="Reading")
    contact = Contact.objects.create(workspace=workspace, name="Reader", email="r@example.test")
    source = Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)
    article = Article.objects.create(
        source=source, dedup_id="one", title="A story", content_hash="b" * 64
    )
    SavedArticle.objects.create(collection=collection, article=article)
    return services.save_digest(
        workspace,
        name="Weekly",
        collections=[collection],
        recipients=[contact],
        schedule="manual",
        send_time=datetime(2026, 1, 1, 8).time(),
        weekday=0,
        day_of_month=1,
        time_zone="UTC",
        mode="review",
        subject="Hello {contact_name}",
        intro="",
        include_summaries=False,
        reply_to=None,
    )


def url(name, digest):
    return reverse(name, args=[digest.workspace.slug, digest.pk])


def test_preview_page_frames_the_body_in_a_sandbox(client, owner, digest):
    client.force_login(owner)

    page = client.get(url("digest_preview", digest))

    assert page.status_code == 200
    html = page.content.decode()
    assert f'<iframe sandbox src="{url("digest_preview_body", digest)}"' in html
    assert "frame-ancestors 'none'" in page.headers["Content-Security-Policy"]


def test_preview_body_csp_is_sandboxed_to_this_view(client, owner, digest):
    client.force_login(owner)

    body = client.get(url("digest_preview_body", digest))

    policy = body.headers["Content-Security-Policy"]
    assert "default-src 'none'" in policy
    assert "style-src 'unsafe-inline'" in policy
    assert "img-src 'self' data:" in policy
    assert "frame-ancestors 'self'" in policy
    assert body.headers["X-Frame-Options"] == "SAMEORIGIN"
    content = body.content.decode()
    assert "A story" in content
    assert "Hello Jordan Example" in content
    edit = client.get(url("digest_edit", digest))
    assert "frame-ancestors 'none'" in edit.headers["Content-Security-Policy"]
    assert edit.headers["X-Frame-Options"] == "DENY"


def test_preview_is_for_owners_only(client, digest):
    stranger = User.objects.create_user("eve")
    client.force_login(stranger)

    assert client.get(url("digest_preview", digest)).status_code == 404
    assert client.get(url("digest_preview_body", digest)).status_code == 404
    assert client.post(url("digest_test_send", digest)).status_code == 404


def test_test_send_goes_to_me_only_and_is_throttled(client, owner, digest):
    client.force_login(owner)

    response = client.post(url("digest_test_send", digest))

    assert response.status_code == 302
    assert [sent.to for sent in mail.outbox] == [["alice@example.test"]]
    assert mail.outbox[0].subject == "Hello Alice A"
    entry = AuditEntry.objects.get(action=AuditAction.DIGEST_TEST_SENT)
    assert entry.target == f"digest:{digest.pk}"
    assert entry.workspace == digest.workspace
    assert "alice" not in str(entry.detail)

    for _ in range(DIGEST_TEST.limit - 1):
        client.post(url("digest_test_send", digest))
    assert client.post(url("digest_test_send", digest)).status_code == 429
    assert len(mail.outbox) == DIGEST_TEST.limit


def test_test_send_falls_back_to_username_and_needs_an_address(client, owner, digest):
    client.force_login(owner)
    owner.display_name = ""
    owner.save()
    client.post(url("digest_test_send", digest))
    assert mail.outbox[0].subject == "Hello alice"

    owner.email = ""
    owner.save()
    response = client.post(url("digest_test_send", digest), follow=True)
    assert len(mail.outbox) == 1
    assert "no email address" in response.content.decode()


def test_test_send_requires_post(client, owner, digest):
    client.force_login(owner)

    assert client.get(url("digest_test_send", digest)).status_code == 405


def test_editor_links_to_preview_and_test(client, owner, digest):
    client.force_login(owner)

    page = client.get(url("digest_edit", digest)).content.decode()

    assert url("digest_preview", digest) in page
    assert f'action="{url("digest_test_send", digest)}"' in page
