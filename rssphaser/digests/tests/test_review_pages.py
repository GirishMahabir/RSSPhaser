import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from django.core import mail
from django.urls import reverse

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article
from rssphaser.core.audit import AuditAction
from rssphaser.core.models import AuditEntry, InstanceSettings
from rssphaser.digests import notify, runs, services
from rssphaser.digests.models import Contact, DigestRun, OutboundEmail
from rssphaser.library.models import Collection, SavedArticle
from rssphaser.sources.models import Source

pytestmark = pytest.mark.usefixtures("digests_on")

HTMX = {"HTTP_HX_REQUEST": "true"}
NOW = datetime(2030, 3, 8, 8, tzinfo=UTC)


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice", email="alice@example.test")


@pytest.fixture
def workspace(owner):
    return owner.personal_workspace


@pytest.fixture
def digest(workspace):
    collection = Collection.objects.create(workspace=workspace, name="Reading")
    contact = Contact.objects.create(workspace=workspace, name="Reader", email="r@example.test")
    source = Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)
    for title in ("One", "Two", "Three"):
        article = Article.objects.create(
            source=source, dedup_id=title, title=title, content_hash="b" * 64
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
        subject="News",
        intro="",
        include_summaries=False,
        reply_to=None,
    )


@pytest.fixture
def run(digest):
    return runs.freeze(digest, now=NOW)


def url(name, workspace, *args):
    return reverse(name, args=[workspace.slug, *args])


def reviewed(run, token=None):
    """The form data an approve carries: its one-time token and the draft as the page showed it."""
    state = runs.items_state(runs.ordered_items(run))
    return {"request_token": token or uuid.uuid4(), "reviewed_state": state}


def titles_in_order(run):
    return [item.title for item in run.items.order_by("position", "pk")]


def item_url(name, workspace, run, title):
    item = run.items.get(title=title)
    return url(name, workspace, run.pk, item.pk)


def test_review_toggles_reorders_and_edits_intro_in_place(client, owner, workspace, run):
    client.force_login(owner)
    page = client.get(url("run_review", workspace, run.pk)).content.decode()
    assert "One" in page and "Approve, send" in page
    first = titles_in_order(run)[0]

    response = client.post(item_url("run_item_included", workspace, run, first), **HTMX)
    assert response.status_code == 200
    assert 'id="items"' in response.content.decode()
    assert "<html" not in response.content.decode()
    assert 'id="preview-frame"' in response.content.decode()
    assert 'hx-swap-oob="true"' in response.content.decode()
    assert run.items.get(title=first).included is False

    before = titles_in_order(run)
    last = before[-1]
    client.post(item_url("run_item_up", workspace, run, last), **HTMX)
    client.post(item_url("run_item_down", workspace, run, first), **HTMX)
    order = titles_in_order(run)
    assert order == [last, first, before[1]]
    assert sorted(run.items.values_list("position", flat=True)) == [1, 2, 3]

    plain = client.post(item_url("run_item_included", workspace, run, first), {"included": "1"})
    assert plain.status_code == 302
    assert run.items.get(title=first).included is True

    client.post(url("run_intro", workspace, run.pk), {"intro": "Two flaws this week."})
    run.refresh_from_db()
    assert run.intro == "Two flaws this week."
    assert (
        "Two flaws this week." in client.get(url("run_review", workspace, run.pk)).content.decode()
    )


def test_item_actions_on_a_handled_run_are_refused_without_change(client, owner, workspace, run):
    client.force_login(owner)
    runs.skip(run, by=owner)
    title = titles_in_order(run)[0]

    response = client.post(item_url("run_item_included", workspace, run, title), follow=True)

    assert response.status_code == 200
    assert run.items.get(title=title).included is True
    assert "no longer a draft" in response.content.decode()
    client.post(url("run_intro", workspace, run.pk), {"intro": "late"})
    run.refresh_from_db()
    assert run.intro == ""


def test_approve_and_skip_from_the_review_page(client, owner, workspace, digest, run):
    client.force_login(owner)
    token = uuid.uuid4()

    response = client.post(url("run_approve", workspace, run.pk), reviewed(run, token))
    assert response.status_code == 302
    run.refresh_from_db()
    assert run.status == "queued"
    assert OutboundEmail.objects.filter(run=run).count() == 1
    assert AuditEntry.objects.filter(action=AuditAction.DIGEST_APPROVED).count() == 1

    again = client.post(url("run_approve", workspace, run.pk), reviewed(run, token), follow=True)
    assert OutboundEmail.objects.filter(run=run).count() == 1
    assert "already" in again.content.decode()

    second = runs.freeze(digest, now=NOW)
    assert second is None
    skipped = DigestRun.objects.create(digest=digest, window_end=NOW, subject="s")
    client.post(url("run_skip", workspace, skipped.pk), {"request_token": uuid.uuid4()})
    skipped.refresh_from_db()
    assert skipped.status == "skipped"


def test_approve_over_the_daily_limit_shows_the_message(client, owner, workspace, run):
    InstanceSettings.objects.update(quota_digest_emails_per_day=1)
    run.digest.recipients.create(
        contact=Contact.objects.create(workspace=workspace, name="B", email="b@example.test")
    )
    client.force_login(owner)

    response = client.post(url("run_approve", workspace, run.pk), reviewed(run), follow=True)

    assert "limited to 1 digest emails a day" in response.content.decode()
    run.refresh_from_db()
    assert run.status == "draft"


def test_run_of_another_digest_or_workspace_is_404(client, owner, workspace, run):
    stranger = User.objects.create_user("bob", email="bob@example.test")
    theirs = stranger.personal_workspace
    client.force_login(owner)
    item = run.items.first()
    token = {"request_token": uuid.uuid4()}

    assert client.get(url("run_review", theirs, run.pk)).status_code == 404
    assert client.get(url("run_preview_body", theirs, run.pk)).status_code == 404
    assert client.post(url("run_approve", theirs, run.pk), token).status_code == 404
    assert client.post(url("run_skip", theirs, run.pk), token).status_code == 404
    assert client.post(url("run_intro", theirs, run.pk), {"intro": "x"}).status_code == 404
    assert client.post(url("run_item_included", theirs, run.pk, item.pk)).status_code == 404
    assert client.get(url("digest_runs", theirs, run.digest_id)).status_code == 404
    assert client.get(url("run_review", workspace, run.pk + 999)).status_code == 404
    assert (
        client.post(url("run_item_included", workspace, run.pk, item.pk + 999)).status_code == 404
    )
    run.refresh_from_db()
    assert run.status == "draft"

    other = Collection.objects.create(workspace=theirs, name="Theirs")
    foreign = services.save_digest(
        theirs,
        name="Theirs",
        collections=[other],
        recipients=[],
        schedule="manual",
        send_time=datetime(2026, 1, 1, 8).time(),
        weekday=0,
        day_of_month=1,
        time_zone="UTC",
        mode="review",
        subject="s",
        intro="",
        include_summaries=False,
        reply_to=None,
    )
    foreign_run = DigestRun.objects.create(digest=foreign, window_end=NOW, subject="s")
    assert client.get(url("run_review", workspace, foreign_run.pk)).status_code == 404


def test_delivery_history_shows_each_recipient(client, owner, workspace, run):
    client.force_login(owner)
    runs.approve(run, by=owner, request_token=uuid.uuid4(), now=NOW)
    row = OutboundEmail.objects.get(run=run)
    row.status = "failed"
    row.attempts = 3
    row.error = "Mailbox full"
    row.save()

    page = client.get(url("run_review", workspace, run.pk)).content.decode()

    assert "r@example.test" in page
    assert "Failed" in page and "Mailbox full" in page
    assert "Approve, send" not in page
    listing = client.get(url("digest_runs", workspace, run.digest_id)).content.decode()
    assert url("run_review", workspace, run.pk) in listing


def test_review_preview_shows_only_included_items_of_the_run(client, owner, workspace, run):
    client.force_login(owner)
    run.items.filter(title="Two").update(included=False)

    body = client.get(url("run_preview_body", workspace, run.pk))

    assert body.status_code == 200
    html = body.content.decode()
    assert "One" in html and "Three" in html and "Two" not in html
    assert "sandbox" in client.get(url("run_review", workspace, run.pk)).content.decode()


def test_send_test_from_the_review_page_goes_to_me_only(client, owner, workspace, run):
    client.force_login(owner)
    client.post(url("run_test_send", workspace, run.pk))
    assert [m.to for m in mail.outbox] == [["alice@example.test"]]


def test_send_now_from_editor_is_idempotent(client, owner, workspace, digest):
    client.force_login(owner)
    editor = client.get(url("digest_edit", workspace, digest.pk)).content.decode()
    assert url("digest_send_now", workspace, digest.pk) in editor
    token = {"request_token": uuid.uuid4()}

    first = client.post(url("digest_send_now", workspace, digest.pk), token)
    second = client.post(url("digest_send_now", workspace, digest.pk), token)

    assert DigestRun.objects.filter(digest=digest).count() == 1
    assert OutboundEmail.objects.count() == 1
    assert first["Location"] == second["Location"]
    run = DigestRun.objects.get()
    assert first["Location"] == url("run_review", workspace, run.pk)
    assert AuditEntry.objects.filter(action=AuditAction.DIGEST_SENT_NOW).count() == 1


def test_send_now_with_nothing_new_says_so(client, owner, workspace, digest):
    client.force_login(owner)
    runs.send_now(digest, by=owner, request_token=uuid.uuid4(), now=NOW)

    response = client.post(
        url("digest_send_now", workspace, digest.pk), {"request_token": uuid.uuid4()}, follow=True
    )

    assert "Nothing new to send" in response.content.decode()
    assert DigestRun.objects.count() == 1


def test_review_is_for_owners_only(client, workspace, run):
    outsider = User.objects.create_user("carol", email="c@example.test")
    client.force_login(outsider)
    assert client.get(url("run_review", workspace, run.pk)).status_code == 404


def test_owner_notification_links_to_the_review_page(workspace, run):
    notify.notify_owners(run)

    assert url("run_review", workspace, run.pk) in mail.outbox[0].body


def test_the_preview_frame_address_changes_with_each_item_change(client, owner, workspace, run):
    client.force_login(owner)
    title = titles_in_order(run)[0]
    frame = re.compile(r'id="preview-frame" sandbox src="([^"]+)"')
    before = frame.search(client.get(url("run_review", workspace, run.pk)).content.decode())

    response = client.post(item_url("run_item_included", workspace, run, title), **HTMX)

    after = frame.search(response.content.decode())
    assert before.group(1) != after.group(1)


def test_an_item_of_another_run_of_the_same_workspace_is_404(client, owner, workspace, digest, run):
    other = DigestRun.objects.create(digest=digest, window_end=NOW, subject="s")
    client.force_login(owner)
    item = run.items.first()

    assert client.post(url("run_item_included", workspace, other.pk, item.pk)).status_code == 404
    assert client.post(url("run_item_up", workspace, other.pk, item.pk)).status_code == 404
    assert run.items.get(pk=item.pk).included is True


def test_skipping_a_skipped_run_says_it_was_already_handled(client, owner, workspace, run):
    client.force_login(owner)
    runs.skip(run, by=owner)

    response = client.post(url("run_skip", workspace, run.pk), follow=True)

    assert "already handled" in response.content.decode()


def test_approve_is_refused_when_the_draft_changed_since_the_page_was_opened(
    client, owner, workspace, digest, run
):
    client.force_login(owner)
    opened = reviewed(run)
    collection = digest.collections.get()
    article = Article.objects.create(
        source=Source.objects.get(), dedup_id="late", title="Late", content_hash="b" * 64
    )
    saved = SavedArticle.objects.create(collection=collection, article=article)
    SavedArticle.objects.filter(pk=saved.pk).update(added_at=NOW + timedelta(hours=1))
    runs.freeze(digest, now=NOW + timedelta(hours=2))  # a scheduled run merges it into the draft

    response = client.post(url("run_approve", workspace, run.pk), opened, follow=True)

    assert "changed since you opened it" in response.content.decode()
    run.refresh_from_db()
    assert run.status == "draft"
    assert not OutboundEmail.objects.exists()
    again = client.post(url("run_approve", workspace, run.pk), reviewed(run))
    assert again.status_code == 302
    run.refresh_from_db()
    assert run.status == "queued"


def test_the_review_page_and_every_item_change_carry_the_current_state(
    client, owner, workspace, run
):
    client.force_login(owner)
    field = re.compile(r'name="reviewed_state" value="([0-9a-f]+)"')
    page = client.get(url("run_review", workspace, run.pk)).content.decode()
    assert field.search(page).group(1) == reviewed(run)["reviewed_state"]

    changed = client.post(item_url("run_item_included", workspace, run, "One"), **HTMX)

    body = changed.content.decode()
    assert field.search(body).group(1) == reviewed(run)["reviewed_state"]
    assert field.search(body).group(1) != field.search(page).group(1)
    assert re.search(r'<input[^>]*name="reviewed_state"[^>]*hx-swap-oob="true"', body)


def test_approving_a_run_with_nothing_included_says_it_was_skipped(client, owner, workspace, run):
    run.items.update(included=False)
    client.force_login(owner)

    response = client.post(url("run_approve", workspace, run.pk), reviewed(run), follow=True)

    page = response.content.decode()
    assert "Nothing was included, so this period was skipped." in page
    assert "emails are queued" not in page


def test_approving_a_run_nobody_is_subscribed_to_says_nothing_was_sent(
    client, owner, workspace, run
):
    run.digest.recipients.update(unsubscribed_at=NOW)
    client.force_login(owner)

    response = client.post(url("run_approve", workspace, run.pk), reviewed(run), follow=True)

    page = response.content.decode()
    assert "Nobody is subscribed, so nothing was sent." in page
    assert "emails are queued" not in page


def test_send_now_to_nobody_says_nothing_was_sent(client, owner, workspace, digest):
    digest.recipients.update(unsubscribed_at=NOW)
    client.force_login(owner)

    response = client.post(
        url("digest_send_now", workspace, digest.pk), {"request_token": uuid.uuid4()}, follow=True
    )

    assert "Nobody is subscribed, so nothing was sent." in response.content.decode()


def test_send_now_asks_for_confirmation_with_the_recipient_count(client, owner, workspace, digest):
    other = Contact.objects.create(workspace=workspace, name="B", email="b@example.test")
    digest.recipients.create(contact=other, unsubscribed_at=NOW)  # never mailed: not counted
    client.force_login(owner)
    editor = client.get(url("digest_edit", workspace, digest.pk)).content.decode()
    assert (
        f'<form method="post" action="{url("digest_send_now", workspace, digest.pk)}"' not in editor
    )

    page = client.get(url("digest_send_now", workspace, digest.pk))

    html = page.content.decode()
    assert page.status_code == 200
    assert "1 recipient" in html
    assert 'name="request_token"' in html
    assert not DigestRun.objects.exists()  # looking sends nothing


def test_the_tick_sets_the_state_so_a_form_without_javascript_works(client, owner, workspace, run):
    client.force_login(owner)
    page = client.get(url("run_review", workspace, run.pk)).content.decode()
    assert 'type="checkbox" name="included"' in page
    assert "<noscript>" in page  # the button that submits the tick when scripts are off
    address = item_url("run_item_included", workspace, run, "One")

    client.post(address)
    client.post(address)  # unticked twice: still unticked, not flipped back
    assert run.items.get(title="One").included is False

    client.post(address, {"included": "1"})
    client.post(address, {"included": "1"})
    assert run.items.get(title="One").included is True
