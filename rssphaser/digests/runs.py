"""A digest edition: freeze what it will send, review or approve it, and queue the emails.

Freezing copies the saved articles into run items, so later edits to a collection change
nothing in a run under review. Telling owners about drafts lives in `notify`.
"""

import hashlib
from datetime import UTC, datetime
from typing import NamedTuple

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from rssphaser.core import audit, quotas
from rssphaser.core.audit import AuditAction
from rssphaser.core.services import record_event
from rssphaser.digests.models import Digest, DigestRun, DigestRunItem, OutboundEmail
from rssphaser.library.items import live, move_within
from rssphaser.library.models import SavedArticle

# How much of an article's plain text a summary shows. Every item stores it; the message shows
# it only while the digest's "include summaries" option is on.
SUMMARY_LENGTH = 300

# A run never holds more than this many items (rows saved at the very same instant stay
# together). The oldest unsent articles go first and the rest wait for the next run.
MAX_ITEMS_PER_RUN = 200

Status = DigestRun.Status


class DraftChanged(ValidationError):
    """The draft is not the one the reviewer looked at: items joined or were changed since."""

    def __init__(self):
        super().__init__(
            _("This draft changed since you opened it. Check the new articles and try again."),
            code="draft_changed",
        )


def items_state(items) -> str:
    """A short value that changes whenever an item is added, ticked or moved."""
    state = ",".join(f"{item.pk}:{int(item.included)}" for item in items)
    return hashlib.sha256(state.encode()).hexdigest()[:10]


class Snapshot(NamedTuple):
    items: list[DigestRunItem]
    # `until`, or earlier when the item limit cut the window short: the next run starts there.
    window_end: datetime


def snapshot_items(
    digest: Digest,
    since: datetime | None,
    until: datetime,
    *,
    unsent_only: bool = False,
    limit: int | None = None,
) -> Snapshot:
    """Unsaved items for the articles saved to the digest's collections in (since, until].

    Only collections of the digest's own workspace count, whatever is attached to the digest:
    a collection another workspace owns is never read. Removed rows are left out. Past `limit`
    (MAX_ITEMS_PER_RUN unless given) the oldest are taken and the window ends at the last of
    them, so nothing is skipped; the
    items are ordered by collection name and position.
    """
    own_collections = digest.collections.filter(workspace=digest.workspace)
    saved = SavedArticle.objects.filter(live(), collection__in=own_collections, added_at__lte=until)
    if since is not None:
        saved = saved.filter(added_at__gt=since)
    if unsent_only:
        saved = saved.exclude(article_id__in=_frozen_article_ids(digest))
    taken, window_end = _within_limit(saved, limit or MAX_ITEMS_PER_RUN, until)
    rows = list(taken.select_related("article", "collection"))
    rows.sort(key=lambda row: (row.collection.name, row.position, row.pk))
    items = [_item(row, position) for position, row in enumerate(rows)]
    return Snapshot(items, window_end)


def _within_limit(saved, limit: int, until: datetime):
    """The rows to take (`limit` is at least 1), and where their window ends: `until`, or the
    added_at of the limit-th oldest row when more are waiting."""
    cutoff = saved.order_by("added_at", "pk")[limit - 1 : limit].first()
    if cutoff is None or not saved.filter(added_at__gt=cutoff.added_at).exists():
        return saved, until
    return saved.filter(added_at__lte=cutoff.added_at), cutoff.added_at


def _frozen_article_ids(digest: Digest):
    """Articles a digest never sends twice: everything in its draft (kept or left out by the
    reviewer) and what queued or done runs carry. A move between two of its collections gives
    the article a new `added_at` (and may revive another row of it), which would otherwise
    bring it back."""
    in_draft = Q(run__status=Status.DRAFT)
    sent = Q(run__status__in=(Status.QUEUED, Status.DONE), included=True)
    frozen = DigestRunItem.objects.filter(in_draft | sent, run__digest=digest)
    return frozen.filter(saved_article__isnull=False).values("saved_article__article_id")


def _item(saved: SavedArticle, position: int) -> DigestRunItem:
    return DigestRunItem(
        saved_article=saved,
        collection_name=saved.collection.name,
        title=saved.article.title,
        link=saved.link,
        source_label=saved.source_label,
        published_at=saved.article.published_at,
        client_note=saved.client_note,
        summary=saved.article.text[:SUMMARY_LENGTH],
        position=position,
    )


def pending_draft(digest: Digest) -> DigestRun | None:
    return digest.runs.filter(status=Status.DRAFT).order_by("-created_at", "-pk").first()


def freeze(digest: Digest, *, now: datetime | None = None) -> DigestRun | None:
    """Freeze what is new since the cursor into a draft run; None when nothing is new.

    A digest with a draft already gets the new items appended to it instead (the draft's own
    items keep their choices and order), and that draft is returned.
    """
    now = now or timezone.now()
    with transaction.atomic():
        # Locked so two freezes of one digest cannot each create a draft.
        locked = Digest.objects.select_for_update().get(pk=digest.pk)
        draft = pending_draft(locked)
        if draft is None:
            return _create_draft(locked, now)
        return _extend_draft(locked, draft, now)


def _create_draft(digest: Digest, now: datetime) -> DigestRun | None:
    snapshot = snapshot_items(digest, digest.cursor, now, unsent_only=True)
    if not snapshot.items:
        return None
    run = DigestRun.objects.create(
        digest=digest,
        window_start=digest.cursor,
        window_end=snapshot.window_end,
        subject=digest.subject,
        intro=digest.intro,
    )
    _store_items(run, snapshot.items, first_position=0)
    record_event(
        "digest.drafted",
        workspace=digest.workspace,
        payload={"digest_id": digest.pk, "run_id": run.pk},
    )
    return run


def _extend_draft(digest: Digest, draft: DigestRun, now: datetime) -> DigestRun | None:
    room = MAX_ITEMS_PER_RUN - draft.items.count()
    if room <= 0:
        return None  # a full draft takes nothing more: approve or skip it first
    snapshot = snapshot_items(digest, draft.window_end, now, unsent_only=True, limit=room)
    if not snapshot.items:
        return None
    last = draft.items.order_by("-position").first()
    first_position = last.position + 1 if last else 0
    _store_items(draft, snapshot.items, first_position=first_position)
    draft.window_end = snapshot.window_end
    draft.save(update_fields=["window_end"])
    return draft


def _store_items(run: DigestRun, items: list[DigestRunItem], *, first_position: int) -> None:
    for offset, item in enumerate(items):
        item.run = run
        item.position = first_position + offset
    DigestRunItem.objects.bulk_create(items)


def approve(
    run: DigestRun,
    *,
    by,
    request_token,
    request=None,
    reviewed_state: str | None = None,
    now: datetime | None = None,
):
    """Queue the run's emails; False when the run was already approved or skipped.

    `reviewed_state` is the `items_state` of the draft the reviewer saw: when the draft no
    longer matches, DraftChanged is raised. Raises QuotaExceeded when the daily limit of digest
    emails is reached. Either way nothing is changed.
    """
    return _approve(
        run,
        AuditAction.DIGEST_APPROVED,
        by=by,
        request_token=request_token,
        request=request,
        reviewed_state=reviewed_state,
        now=now,
    )


def _approve(run, action, *, by, request_token, request, reviewed_state, now) -> bool:
    now = now or timezone.now()
    with transaction.atomic():
        if not _lock_draft(run):
            return False
        _refuse_if_changed(run, reviewed_state)
        drop_stale_items(run)
        _check_quota(run, now)
        changes = {
            "status": Status.QUEUED,
            "approved_at": now,
            "approved_by": by,
            "request_token": request_token,
        }
        DigestRun.objects.filter(pk=run.pk).update(**changes)
        queue(run)
        _audit(action, run, by, request)
    run.refresh_from_db()
    return True


def _refuse_if_changed(run: DigestRun, reviewed_state: str | None) -> None:
    if reviewed_state is not None and items_state(ordered_items(run)) != reviewed_state:
        raise DraftChanged


def _lock_draft(run: DigestRun) -> bool:
    """Take the digest's lock, then read the run again under it; False unless it is a draft.

    One lock order everywhere (digest, then run), and the run's fields come from the database,
    so a stale object can neither rewind the cursor nor approve twice.
    """
    Digest.objects.select_for_update().get(pk=run.digest_id)
    run.refresh_from_db(from_queryset=DigestRun.objects.select_for_update())
    return run.status == Status.DRAFT


def skip(run: DigestRun, *, by, request=None) -> bool:
    """Send nothing for this run; the next one starts where this window ended."""
    with transaction.atomic():
        if not _lock_draft(run):
            return False
        DigestRun.objects.filter(pk=run.pk).update(status=Status.SKIPPED)
        run.status = Status.SKIPPED
        _advance_cursor(run)
        _audit(AuditAction.DIGEST_SKIPPED, run, by, request)
    return True


def send_now(
    digest: Digest, *, by, request_token, request=None, now: datetime | None = None
) -> DigestRun | None:
    """Freeze what is new (merging into a pending draft) and approve it at once.

    A repeated request with the same token returns the run it made. None when there is
    nothing new and no draft.
    """
    already = DigestRun.objects.filter(digest=digest, request_token=request_token).first()
    if already is not None:
        return already
    run = freeze(digest, now=now) or pending_draft(digest)
    if run is None:
        return None
    try:
        _approve(
            run,
            AuditAction.DIGEST_SENT_NOW,
            by=by,
            request_token=request_token,
            request=request,
            reviewed_state=None,
            now=now,
        )
    except IntegrityError:
        # A true double submit: the other request stored the token first.
        winner = DigestRun.objects.filter(request_token=request_token).first()
        if winner is None:
            raise
        return winner
    return run


def ordered_items(run: DigestRun) -> list[DigestRunItem]:
    return list(run.items.order_by("position", "pk"))


def set_included(run: DigestRun, item: DigestRunItem, included: bool) -> bool:
    """Tick or untick an item; False (nothing changed) once the run is no longer a draft."""
    with transaction.atomic():
        if not _lock_draft(run):
            return False
        DigestRunItem.objects.filter(pk=item.pk).update(included=included)
    return True


def move_item(run: DigestRun, item: DigestRunItem, step: int) -> bool:
    """Move an item one place (-1 up, 1 down); False once the run is no longer a draft."""
    with transaction.atomic():
        if not _lock_draft(run):
            return False
        move_within(ordered_items(run), item.pk, step)
    return True


def set_intro(run: DigestRun, intro: str) -> bool:
    """Replace the run's introduction; False once the run is no longer a draft."""
    with transaction.atomic():
        if not _lock_draft(run):
            return False
        DigestRun.objects.filter(pk=run.pk).update(intro=intro)
        run.intro = intro
    return True


def drop_stale_items(run: DigestRun) -> None:
    """Leave out items whose saved article is gone or whose collection left the workspace."""
    workspace_id = run.digest.workspace_id
    gone = Q(saved_article__isnull=True) | ~live("saved_article__")
    left = ~Q(saved_article__collection__workspace_id=workspace_id)
    run.items.filter(gone | left, included=True).update(included=False)


def queue(run: DigestRun) -> int:
    """Create one pending email per subscribed recipient; returns how many.

    Runs inside approve's transaction, after it pruned stale items and moved the run to
    `queued`. A run with nothing included is marked skipped, one nobody is subscribed to is
    marked done: neither is left `queued` for good.
    """
    if not run.items.filter(included=True).exists():
        _finish(run, Status.SKIPPED)
        return 0
    emails = [
        OutboundEmail(run=run, recipient=recipient, email=recipient.contact.email)
        for recipient in subscribed_recipients(run.digest)
    ]
    OutboundEmail.objects.bulk_create(emails)
    if not emails:
        _finish(run, Status.DONE)
        return 0
    _advance_cursor(run)
    record_event(
        "digest.sent",
        workspace=run.digest.workspace,
        payload={"digest_id": run.digest_id, "run_id": run.pk},
    )
    return len(emails)


def _finish(run: DigestRun, status: str) -> None:
    DigestRun.objects.filter(pk=run.pk).update(status=status)
    run.status = status
    _advance_cursor(run)


def subscribed_recipients(digest: Digest):
    """The recipients that would get an email: those who have not unsubscribed."""
    recipients = digest.recipients.filter(unsubscribed_at__isnull=True)
    return recipients.select_related("contact")


def _check_quota(run: DigestRun, now: datetime) -> None:
    """Raise QuotaExceeded when this run's emails do not fit in today's allowance (UTC)."""
    midnight = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    today = OutboundEmail.objects.filter(
        run__digest__workspace=run.digest.workspace_id, created_at__gte=midnight
    )
    adding = subscribed_recipients(run.digest).count()
    quotas.check_room("digest_emails", used=today.count(), adding=adding)


def _advance_cursor(run: DigestRun) -> None:
    digest = run.digest
    digest.cursor = run.window_end
    digest.save(update_fields=["cursor"])


def _audit(action: str, run: DigestRun, by, request) -> None:
    audit.record(
        action,
        request=request,
        actor=by,
        target=f"run:{run.pk}",
        workspace=run.digest.workspace,
    )
