import uuid
from datetime import UTC, datetime, timedelta

import pytest
from django.core import mail

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article
from rssphaser.core.audit import AuditAction
from rssphaser.core.models import AuditEntry, Event, InstanceSettings
from rssphaser.core.quotas import QuotaExceeded
from rssphaser.digests import due, notify, outbox, runs, services
from rssphaser.digests.models import Contact, Digest, DigestRecipient, DigestRun, OutboundEmail
from rssphaser.library import items
from rssphaser.library.models import Collection, SavedArticle
from rssphaser.sources.models import Source

pytestmark = pytest.mark.usefixtures("digests_on")

T0 = datetime(2026, 3, 1, 8, tzinfo=UTC)
DAY = timedelta(days=1)


@pytest.fixture
def owner(db):
    return User.objects.create_user("alice", email="alice@example.test")


@pytest.fixture
def workspace(owner):
    return owner.personal_workspace


@pytest.fixture
def collection(workspace):
    return Collection.objects.create(workspace=workspace, name="Reading")


@pytest.fixture
def source(db):
    return Source.objects.create(kind="rss", config={}, fetch_key="a" * 64)


@pytest.fixture
def contacts(workspace):
    return [
        Contact.objects.create(workspace=workspace, name=name, email=f"{name}@example.test")
        for name in ("one", "two")
    ]


def make_digest(workspace, collection, contacts, **overrides):
    values = {
        "name": "Weekly",
        "collections": [collection],
        "recipients": contacts,
        "schedule": "daily",
        "send_time": T0.time(),
        "weekday": 0,
        "day_of_month": 1,
        "time_zone": "UTC",
        "mode": "review",
        "subject": "News",
        "intro": "",
        "include_summaries": False,
        "reply_to": None,
    }
    return services.save_digest(workspace, **{**values, **overrides})


@pytest.fixture
def digest(workspace, collection, contacts):
    return make_digest(workspace, collection, contacts)


def add(collection, source, title, at):
    article = Article.objects.create(
        source=source, dedup_id=title, title=title, content_hash="b" * 64
    )
    saved = SavedArticle.objects.create(collection=collection, article=article)
    SavedArticle.objects.filter(pk=saved.pk).update(added_at=at)
    return saved


def titles(run):
    return [item.title for item in run.items.order_by("position")]


def approve(run, by=None, token=None):
    return runs.approve(run, by=by, request_token=token or uuid.uuid4(), now=T0 + 10 * DAY)


def test_freeze_takes_items_added_since_cursor_only(digest, collection, source):
    add(collection, source, "old", T0)
    add(collection, source, "new", T0 + DAY)
    digest.cursor = T0
    digest.save()

    run = runs.freeze(digest, now=T0 + 2 * DAY)

    assert titles(run) == ["new"]
    assert run.window_start == T0
    assert run.window_end == T0 + 2 * DAY
    assert run.status == "draft"
    assert Event.objects.filter(kind="digest.drafted").count() == 1


def test_a_capped_run_takes_the_oldest_and_the_rest_goes_in_the_next_run(
    digest, collection, source, monkeypatch
):
    monkeypatch.setattr(runs, "MAX_ITEMS_PER_RUN", 3)
    for number in range(5):
        add(collection, source, f"item{number}", T0 + timedelta(hours=number))

    run = runs.freeze(digest, now=T0 + DAY)

    assert titles(run) == ["item0", "item1", "item2"]
    assert run.window_start is None
    assert run.window_end == T0 + timedelta(hours=2)  # where the next run starts
    assert approve(run)
    digest.refresh_from_db()
    assert digest.cursor == run.window_end
    second = runs.freeze(digest, now=T0 + 2 * DAY)
    assert titles(second) == ["item3", "item4"]
    assert second.window_end == T0 + 2 * DAY


def test_a_merge_never_grows_a_draft_past_the_cap(digest, collection, source, monkeypatch):
    monkeypatch.setattr(runs, "MAX_ITEMS_PER_RUN", 3)
    add(collection, source, "item0", T0)
    draft = runs.freeze(digest, now=T0 + timedelta(minutes=30))
    for number in range(1, 5):
        add(collection, source, f"item{number}", T0 + timedelta(hours=number))

    merged = runs.freeze(digest, now=T0 + DAY)

    assert merged.pk == draft.pk
    assert titles(merged) == ["item0", "item1", "item2"]
    assert merged.window_end == T0 + timedelta(hours=2)
    assert runs.freeze(digest, now=T0 + 2 * DAY) is None  # full: nothing more joins the draft


def test_freeze_merges_into_pending_draft_keeping_choices(digest, collection, source):
    add(collection, source, "first", T0)
    add(collection, source, "second", T0 + timedelta(hours=1))
    draft = runs.freeze(digest, now=T0 + timedelta(hours=2))
    draft.items.filter(title="first").update(included=False)
    add(collection, source, "third", T0 + timedelta(hours=3))

    merged = runs.freeze(digest, now=T0 + timedelta(hours=4))

    assert merged.pk == draft.pk
    assert DigestRun.objects.count() == 1
    assert merged.window_end == T0 + timedelta(hours=4)
    assert titles(merged) == ["first", "second", "third"]
    assert merged.items.get(title="first").included is False
    assert merged.items.get(title="third").included is True


def test_freeze_leaves_out_collections_no_longer_owned(digest, collection, source):
    stranger = User.objects.create_user("bob", email="bob@example.test")
    foreign = Collection.objects.create(workspace=stranger.personal_workspace, name="Theirs")
    digest.collections.add(foreign)
    add(collection, source, "mine", T0)
    add(foreign, source, "theirs", T0)

    run = runs.freeze(digest, now=T0 + DAY)

    assert titles(run) == ["mine"]


def test_empty_period_creates_nothing(digest, collection, source):
    assert runs.freeze(digest, now=T0) is None
    add(collection, source, "old", T0)
    digest.cursor = T0
    digest.save()

    assert runs.freeze(digest, now=T0 + DAY) is None
    assert DigestRun.objects.count() == 0


def test_double_submit_queues_once(digest, collection, source, owner):
    add(collection, source, "story", T0)
    token = uuid.uuid4()

    first = runs.send_now(digest, by=owner, request_token=token, now=T0 + DAY)
    second = runs.send_now(digest, by=owner, request_token=token, now=T0 + DAY)

    assert first.pk == second.pk
    assert OutboundEmail.objects.count() == 2
    assert DigestRun.objects.count() == 1
    assert AuditEntry.objects.filter(action=AuditAction.DIGEST_SENT_NOW).count() == 1


def test_approve_twice_queues_once(digest, collection, source, owner):
    add(collection, source, "story", T0)
    run = runs.freeze(digest, now=T0 + DAY)

    assert approve(run, by=owner) is True
    assert approve(run, by=owner) is False
    assert OutboundEmail.objects.count() == 2


def test_send_now_with_nothing_new_returns_none(digest):
    assert runs.send_now(digest, by=None, request_token=uuid.uuid4(), now=T0) is None


def test_send_now_approves_a_pending_draft(digest, collection, source, owner):
    add(collection, source, "story", T0)
    draft = runs.freeze(digest, now=T0 + DAY)

    run = runs.send_now(digest, by=owner, request_token=uuid.uuid4(), now=T0 + 2 * DAY)

    assert run.pk == draft.pk
    assert run.status == "queued"


def test_approve_queues_one_email_per_subscribed_recipient(digest, collection, source, owner):
    add(collection, source, "story", T0)
    run = runs.freeze(digest, now=T0 + DAY)

    assert approve(run, by=owner)

    run.refresh_from_db()
    digest.refresh_from_db()
    assert run.status == "queued"
    assert run.approved_by == owner
    assert digest.cursor == run.window_end
    emails = OutboundEmail.objects.filter(run=run)
    assert sorted(emails.values_list("email", flat=True)) == [
        "one@example.test",
        "two@example.test",
    ]
    assert set(emails.values_list("status", flat=True)) == {"pending"}
    assert Event.objects.filter(kind="digest.sent").count() == 1
    entry = AuditEntry.objects.get(action=AuditAction.DIGEST_APPROVED)
    assert entry.target == f"run:{run.pk}"


def test_unsubscribed_after_freeze_is_not_queued(digest, collection, source):
    add(collection, source, "story", T0)
    run = runs.freeze(digest, now=T0 + DAY)
    DigestRecipient.objects.filter(contact__email="one@example.test").update(unsubscribed_at=T0)

    approve(run)

    assert list(OutboundEmail.objects.values_list("email", flat=True)) == ["two@example.test"]


def test_items_gone_at_queue_time_are_not_sent(digest, collection, source):
    gone = add(collection, source, "gone", T0)
    moved = add(collection, source, "moved", T0)
    add(collection, source, "kept", T0)
    run = runs.freeze(digest, now=T0 + DAY)
    items.remove(gone)
    stranger = User.objects.create_user("bob", email="bob@example.test")
    foreign = Collection.objects.create(workspace=stranger.personal_workspace, name="Elsewhere")
    SavedArticle.objects.filter(pk=moved.pk).update(collection=foreign)

    approve(run)

    assert list(run.items.filter(included=True).values_list("title", flat=True)) == ["kept"]


def test_run_with_nothing_left_is_skipped_and_advances(digest, collection, source):
    only = add(collection, source, "only", T0)
    run = runs.freeze(digest, now=T0 + DAY)
    items.remove(only)

    assert approve(run)

    run.refresh_from_db()
    digest.refresh_from_db()
    assert run.status == "skipped"
    assert digest.cursor == run.window_end
    assert OutboundEmail.objects.count() == 0


def test_skip_advances_cursor_and_sends_nothing(digest, collection, source, owner):
    add(collection, source, "story", T0)
    run = runs.freeze(digest, now=T0 + DAY)

    assert runs.skip(run, by=owner) is True
    assert runs.skip(run, by=owner) is False

    run.refresh_from_db()
    digest.refresh_from_db()
    assert run.status == "skipped"
    assert digest.cursor == run.window_end
    assert OutboundEmail.objects.count() == 0
    assert AuditEntry.objects.filter(action=AuditAction.DIGEST_SKIPPED).count() == 1


def set_daily_limit(limit):
    InstanceSettings.objects.filter(pk=1).update(quota_digest_emails_per_day=limit)


def test_daily_quota_holds_the_run_and_notifies(workspace, collection, contacts, source, owner):
    digest = make_digest(workspace, collection, contacts, mode="automatic")
    add(collection, source, "story", T0)
    set_daily_limit(1)
    Digest.objects.filter(pk=digest.pk).update(next_run_at=T0)

    due.process_due(now=T0 + DAY)

    run = DigestRun.objects.get()
    digest.refresh_from_db()
    assert run.status == "draft"
    assert digest.cursor is None
    assert OutboundEmail.objects.count() == 0
    assert [m.to for m in mail.outbox] == [["alice@example.test"]]
    assert "limit" in mail.outbox[0].body


def test_by_hand_approve_over_quota_raises_and_changes_nothing(digest, collection, source):
    add(collection, source, "story", T0)
    run = runs.freeze(digest, now=T0 + DAY)
    set_daily_limit(1)

    with pytest.raises(QuotaExceeded):
        runs.approve(run, by=None, request_token=uuid.uuid4())

    run.refresh_from_db()
    assert run.status == "draft"
    assert run.request_token is None


def test_automatic_mode_queues_without_review(workspace, collection, contacts, source):
    digest = make_digest(workspace, collection, contacts, mode="automatic")
    add(collection, source, "story", T0)
    Digest.objects.filter(pk=digest.pk).update(next_run_at=T0)

    handled = due.process_due(now=T0 + DAY)

    digest.refresh_from_db()
    assert handled == 1
    assert OutboundEmail.objects.count() == 2
    assert digest.next_run_at == T0 + DAY + DAY
    entry = AuditEntry.objects.get(action=AuditAction.DIGEST_APPROVED)
    assert entry.actor is None


def test_empty_period_still_advances_next_run(digest):
    Digest.objects.filter(pk=digest.pk).update(next_run_at=T0)

    due.process_due(now=T0 + DAY)

    digest.refresh_from_db()
    assert digest.next_run_at == T0 + 2 * DAY
    assert DigestRun.objects.count() == 0


def test_due_digests_skips_manual_disabled_and_paused(workspace, collection, contacts, digest):
    manual = make_digest(workspace, collection, contacts, name="Manual", schedule="manual")
    off = make_digest(workspace, collection, contacts, name="Off")
    Digest.objects.filter(pk__in=[digest.pk, manual.pk, off.pk]).update(next_run_at=T0)
    Digest.objects.filter(pk=off.pk).update(enabled=False)

    assert list(runs_due(T0)) == [digest]

    workspace.digests_paused = True
    workspace.save()
    assert list(runs_due(T0)) == []
    assert list(runs_due(T0 - DAY)) == []


def runs_due(now):
    return due.due_digests(now)


def test_review_mode_notifies_owners_and_reminds_once_after_48_hours(
    digest, collection, source, workspace
):
    member = User.objects.create_user("carol", email="")
    workspace.memberships.create(user=member, role="admin")
    add(collection, source, "story", T0)
    Digest.objects.filter(pk=digest.pk).update(next_run_at=T0)

    due.process_due(now=T0 + DAY)

    run = DigestRun.objects.get()
    assert run.status == "draft"
    assert OutboundEmail.objects.count() == 0
    assert [m.to for m in mail.outbox] == [["alice@example.test"]]
    assert f"/digests/runs/{run.pk}/" in mail.outbox[0].body

    created = run.created_at
    assert notify.send_reminders(now=created + timedelta(hours=47)) == 0
    assert notify.send_reminders(now=created + timedelta(hours=49)) == 1
    assert notify.send_reminders(now=created + timedelta(hours=60)) == 0
    assert len(mail.outbox) == 2


def test_moved_item_reaches_the_target_collections_digest(workspace, collection, contacts, source):
    archive = Collection.objects.create(workspace=workspace, name="Archive")
    target_digest = make_digest(workspace, archive, contacts, name="Archive digest")
    saved = add(collection, source, "story", T0)
    target_digest.cursor = T0 + DAY
    target_digest.save()

    items.move_to(saved, archive, now=T0 + 2 * DAY)
    run = runs.freeze(target_digest, now=T0 + 3 * DAY)

    assert titles(run) == ["story"]
    assert Event.objects.filter(kind="article.saved").count() == 1


def test_move_onto_a_removed_twin_revives_it_as_new(workspace, collection, source):
    archive = Collection.objects.create(workspace=workspace, name="Archive")
    saved = add(collection, source, "story", T0)
    twin, _ = items.save_article(archive, saved.article, via="manual")
    items.remove(twin)

    items.move_to(saved, archive, now=T0 + 5 * DAY)

    twin.refresh_from_db()
    assert twin.removed_at is None
    assert twin.added_at == T0 + 5 * DAY


H = timedelta(hours=1)


def test_stale_run_object_cannot_rewind_the_cursor(digest, collection, source):
    add(collection, source, "first", T0)
    runs.freeze(digest, now=T0 + H)
    stale = DigestRun.objects.get()
    add(collection, source, "second", T0 + 2 * H)
    runs.freeze(digest, now=T0 + 3 * H)

    assert runs.approve(stale, by=None, request_token=uuid.uuid4()) is True

    digest.refresh_from_db()
    assert digest.cursor == T0 + 3 * H
    assert runs.freeze(digest, now=T0 + 4 * H) is None
    assert OutboundEmail.objects.count() == 2


def test_second_approve_changes_nothing_and_ignores_quota(digest, collection, source):
    saved = add(collection, source, "story", T0)
    add(collection, source, "other", T0)
    run = runs.freeze(digest, now=T0 + DAY)
    set_daily_limit(3)
    assert runs.approve(run, by=None, request_token=uuid.uuid4()) is True
    items.remove(saved)

    assert runs.approve(run, by=None, request_token=uuid.uuid4()) is False

    run.refresh_from_db()
    assert run.status == "queued"
    assert run.items.get(title="story").included is True


def test_failed_approve_leaves_the_run_object_a_draft(digest, collection, source):
    add(collection, source, "story", T0)
    run = runs.freeze(digest, now=T0 + DAY)
    set_daily_limit(1)

    with pytest.raises(QuotaExceeded):
        runs.approve(run, by=None, request_token=uuid.uuid4())

    assert run.status == "draft"


def two_collection_digest(workspace, collection, contacts):
    other = Collection.objects.create(workspace=workspace, name="Other")
    digest = make_digest(workspace, collection, contacts, collections=[collection, other])
    return digest, other


def test_move_within_digest_does_not_duplicate_item_in_draft(
    workspace, collection, contacts, source
):
    digest, other = two_collection_digest(workspace, collection, contacts)
    saved = add(collection, source, "story", T0)
    draft = runs.freeze(digest, now=T0 + H)
    items.move_to(saved, other, now=T0 + 2 * H)

    merged = runs.freeze(digest, now=T0 + 3 * H)

    assert merged is None
    assert titles(draft) == ["story"]


def test_move_within_digest_does_not_resend_an_item_already_sent(
    workspace, collection, contacts, source
):
    digest, other = two_collection_digest(workspace, collection, contacts)
    saved = add(collection, source, "story", T0)
    run = runs.freeze(digest, now=T0 + H)
    approve(run)
    items.move_to(saved, other, now=T0 + 20 * DAY)

    assert runs.freeze(digest, now=T0 + 21 * DAY) is None


def test_stale_check_works_on_a_large_workspace_without_a_list_of_ids(
    digest, collection, source, django_assert_max_num_queries
):
    add(collection, source, "story", T0)
    run = runs.freeze(digest, now=T0 + DAY)

    with django_assert_max_num_queries(1):
        runs.drop_stale_items(run)


def test_run_nobody_is_subscribed_to_is_done_and_sends_no_event(digest, collection, source):
    add(collection, source, "story", T0)
    run = runs.freeze(digest, now=T0 + DAY)
    DigestRecipient.objects.update(unsubscribed_at=T0)

    approve(run)

    run.refresh_from_db()
    digest.refresh_from_db()
    assert run.status == "done"
    assert digest.cursor == run.window_end
    assert Event.objects.filter(kind="digest.sent").count() == 0


def test_reminder_is_retried_when_nobody_could_be_emailed(digest, collection, source, workspace):
    add(collection, source, "story", T0)
    run = runs.freeze(digest, now=T0 + DAY)
    owner = workspace.personal_owner
    User.objects.filter(pk=owner.pk).update(email="")
    later = run.created_at + timedelta(hours=49)

    assert notify.send_reminders(now=later) == 0

    run.refresh_from_db()
    assert run.reminded_at is None


def test_reminders_skip_disabled_digests_and_paused_workspaces(
    digest, collection, source, workspace
):
    add(collection, source, "story", T0)
    run = runs.freeze(digest, now=T0 + DAY)
    later = run.created_at + timedelta(hours=49)
    Digest.objects.filter(pk=digest.pk).update(enabled=False)
    assert notify.send_reminders(now=later) == 0
    Digest.objects.filter(pk=digest.pk).update(enabled=True)
    workspace.digests_paused = True
    workspace.save()
    assert notify.send_reminders(now=later) == 0


def test_send_now_returns_the_run_holding_the_token_on_a_true_double_submit(
    digest, collection, source, monkeypatch
):
    add(collection, source, "story", T0)
    token = uuid.uuid4()
    real_freeze = runs.freeze
    holder = []

    def racing_freeze(digest, *, now=None):
        run = real_freeze(digest, now=now)
        # The other request commits its approval, on its own run, before our claim.
        winner = DigestRun.objects.create(
            digest=digest, status="queued", window_end=T0, request_token=token
        )
        holder.append(winner)
        return run

    monkeypatch.setattr(runs, "freeze", racing_freeze)

    result = runs.send_now(digest, by=None, request_token=token, now=T0 + DAY)

    assert result.pk == holder[0].pk


def test_move_onto_a_removed_twin_does_not_resend_a_sent_article(
    workspace, collection, contacts, source
):
    digest, other = two_collection_digest(workspace, collection, contacts)
    saved = add(collection, source, "story", T0)
    twin, _ = items.save_article(other, saved.article, via="manual")
    items.remove(twin)
    run = runs.freeze(digest, now=T0 + DAY)
    assert titles(run) == ["story"]
    approve(run)

    items.move_to(saved, other, now=T0 + 2 * DAY)

    assert runs.freeze(digest, now=T0 + 3 * DAY) is None


def test_unticking_and_reticking_recipients_keeps_history_and_the_quota(
    workspace, collection, contacts, source
):
    digest = make_digest(workspace, collection, contacts)
    add(collection, source, "a", T0 + DAY)
    run = runs.freeze(digest, now=T0 + 2 * DAY)
    assert approve(run)
    set_daily_limit(2)
    add(collection, source, "b", T0 + 3 * DAY)
    second = runs.freeze(digest, now=T0 + 4 * DAY)
    with pytest.raises(QuotaExceeded):
        approve(second)

    make_digest(workspace, collection, [], digest=digest)
    make_digest(workspace, collection, contacts, digest=digest)

    assert OutboundEmail.objects.filter(run=run).count() == 2  # the history stays
    with pytest.raises(QuotaExceeded):
        approve(second)  # and so does the daily limit


def test_a_recipient_unticked_after_approval_is_not_sent(workspace, collection, contacts, source):
    digest = make_digest(workspace, collection, contacts)
    add(collection, source, "a", T0 + DAY)
    run = runs.freeze(digest, now=T0 + 2 * DAY)
    assert approve(run)

    make_digest(workspace, collection, [contacts[0]], digest=digest)
    outbox.process(now=T0 + 11 * DAY)

    sent = OutboundEmail.objects.filter(status="sent")
    assert [email.email for email in sent] == ["one@example.test"]
    removed = OutboundEmail.objects.get(status="failed")
    assert (removed.recipient, removed.error) == (None, OutboundEmail.REMOVED_ERROR)
    assert removed.email == "two@example.test"


def test_one_failing_digest_does_not_stop_the_others(
    workspace, collection, contacts, monkeypatch, caplog
):
    first = make_digest(workspace, collection, contacts, name="First")
    second = make_digest(workspace, collection, contacts, name="Second")
    Digest.objects.update(next_run_at=T0)
    handled = []

    def broken_for_the_first(digest, now):
        if digest.pk == first.pk:
            raise RuntimeError("template broke")
        handled.append(digest.pk)

    monkeypatch.setattr(due, "_process", broken_for_the_first)

    with caplog.at_level("ERROR", "rssphaser.digests.due"):
        assert due.process_due(now=T0 + DAY) == 2

    assert handled == [second.pk]
    assert "template broke" in caplog.text
    # Both are tried once per period, not again every minute.
    assert set(Digest.objects.values_list("next_run_at", flat=True)) == {T0 + 2 * DAY}


def test_a_failing_reminder_does_not_stop_the_next_one(
    workspace, collection, contacts, source, monkeypatch, caplog
):
    first = make_digest(workspace, collection, contacts, name="First")
    second = make_digest(workspace, collection, contacts, name="Second")
    add(collection, source, "story", T0)
    drafts = [runs.freeze(first, now=T0 + DAY), runs.freeze(second, now=T0 + DAY)]
    real_mail = notify._mail_owners

    def broken_for_the_first(run, title, template, extra):
        if run.pk == drafts[0].pk:
            raise RuntimeError("render broke")
        return real_mail(run, title, template, extra)

    monkeypatch.setattr(notify, "_mail_owners", broken_for_the_first)
    later = drafts[1].created_at + timedelta(hours=49)

    with caplog.at_level("ERROR", "rssphaser.digests.notify"):
        assert notify.send_reminders(now=later) == 1

    assert "render broke" in caplog.text
    drafts[1].refresh_from_db()
    assert drafts[1].reminded_at is not None


def test_approve_refuses_a_draft_that_changed_after_it_was_reviewed(digest, collection, source):
    add(collection, source, "first", T0)
    run = runs.freeze(digest, now=T0 + DAY)
    reviewed_state = runs.items_state(runs.ordered_items(run))
    add(collection, source, "second", T0 + DAY + timedelta(hours=1))
    runs.freeze(digest, now=T0 + 2 * DAY)

    with pytest.raises(runs.DraftChanged):
        runs.approve(
            run,
            by=None,
            request_token=uuid.uuid4(),
            reviewed_state=reviewed_state,
            now=T0 + 3 * DAY,
        )

    run.refresh_from_db()
    assert run.status == "draft"
    assert OutboundEmail.objects.count() == 0
    current = runs.items_state(runs.ordered_items(run))
    assert runs.approve(
        run, by=None, request_token=uuid.uuid4(), reviewed_state=current, now=T0 + 3 * DAY
    )
