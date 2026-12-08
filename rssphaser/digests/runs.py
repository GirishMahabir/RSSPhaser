"""A digest edition: freeze what it will send, review or approve it, and queue the emails.

Freezing copies the saved articles into run items, so later edits to a collection change
nothing in a run under review. Telling owners about drafts lives in `notify`.
"""

from datetime import UTC, datetime

from django.db import transaction
from django.utils import timezone

from rssphaser.core import audit, quotas
from rssphaser.core.audit import AuditAction
from rssphaser.core.services import record_event
from rssphaser.digests.models import Digest, DigestRun, DigestRunItem, OutboundEmail
from rssphaser.library.items import live
from rssphaser.library.models import SavedArticle

# How much of an article's plain text a summary shows.
SUMMARY_LENGTH = 300

# A run never holds more than this many items: the newest ones win.
MAX_ITEMS_PER_RUN = 200

Status = DigestRun.Status


def snapshot_items(digest: Digest, since: datetime | None, until: datetime) -> list[DigestRunItem]:
    """Unsaved items for the articles saved to the digest's collections in (since, until].

    Only collections of the digest's own workspace count, whatever is attached to the digest:
    a collection another workspace owns is never read. Removed rows are left out. Past
    MAX_ITEMS_PER_RUN the newest win; the result is ordered by collection name and position.
    """
    own_collections = digest.collections.filter(workspace=digest.workspace)
    saved = SavedArticle.objects.filter(live(), collection__in=own_collections, added_at__lte=until)
    if since is not None:
        saved = saved.filter(added_at__gt=since)
    saved = saved.select_related("article", "collection")
    newest = list(saved.order_by("-added_at", "-pk")[:MAX_ITEMS_PER_RUN])
    newest.sort(key=lambda row: (row.collection.name, row.position, row.pk))
    return [_item(digest, row, position) for position, row in enumerate(newest)]


def _item(digest: Digest, saved: SavedArticle, position: int) -> DigestRunItem:
    return DigestRunItem(
        saved_article=saved,
        collection_name=saved.collection.name,
        title=saved.article.title,
        link=saved.link,
        source_label=saved.source_label,
        published_at=saved.article.published_at,
        client_note=saved.client_note,
        summary=_summary(digest, saved),
        position=position,
    )


def _summary(digest: Digest, saved: SavedArticle) -> str:
    """The start of the article's plain text, only when the digest asks for summaries."""
    if not digest.include_summaries:
        return ""
    return saved.article.text[:SUMMARY_LENGTH]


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
    items = snapshot_items(digest, digest.cursor, now)
    if not items:
        return None
    run = DigestRun.objects.create(
        digest=digest,
        window_start=digest.cursor,
        window_end=now,
        subject=digest.subject,
        intro=digest.intro,
    )
    _store_items(run, items, first_position=0)
    record_event(
        "digest.drafted",
        workspace=digest.workspace,
        payload={"digest_id": digest.pk, "run_id": run.pk},
    )
    return run


def _extend_draft(digest: Digest, draft: DigestRun, now: datetime) -> DigestRun | None:
    items = snapshot_items(digest, draft.window_end, now)
    if not items:
        return None
    last = draft.items.order_by("-position").first()
    first_position = last.position + 1 if last else 0
    _store_items(draft, items, first_position=first_position)
    draft.window_end = now
    draft.save(update_fields=["window_end"])
    return draft


def _store_items(run: DigestRun, items: list[DigestRunItem], *, first_position: int) -> None:
    for offset, item in enumerate(items):
        item.run = run
        item.position = first_position + offset
    DigestRunItem.objects.bulk_create(items)


def approve(run: DigestRun, *, by, request_token, request=None, now: datetime | None = None):
    """Queue the run's emails; False when the run was already approved or skipped.

    Raises QuotaExceeded, with nothing changed, when the daily limit of digest emails is
    reached.
    """
    return _approve(run, AuditAction.DIGEST_APPROVED, by, request_token, request, now)


def _approve(run, action, by, request_token, request, now) -> bool:
    now = now or timezone.now()
    with transaction.atomic():
        drop_stale_items(run)
        _check_quota(run, now)
        approved = _claim(
            run,
            status=Status.QUEUED,
            approved_at=now,
            approved_by=by,
            request_token=request_token,
        )
        if not approved:
            return False
        queue(run)
        _audit(action, run, by, request)
    return True


def _claim(run: DigestRun, **changes) -> bool:
    """Update a draft run (to the `status` in `changes`); False when another request already
    moved it. One conditional UPDATE decides, so a double submit works once."""
    moved = DigestRun.objects.filter(pk=run.pk, status=Status.DRAFT).update(**changes)
    if moved:
        for name, value in changes.items():
            setattr(run, name, value)
    return bool(moved)


def skip(run: DigestRun, *, by, request=None) -> bool:
    """Send nothing for this run; the next one starts where this window ended."""
    with transaction.atomic():
        if not _claim(run, status=Status.SKIPPED):
            return False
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
    _approve(run, AuditAction.DIGEST_SENT_NOW, by, request_token, request, now)
    return run


def drop_stale_items(run: DigestRun) -> None:
    """Leave out items whose saved article is gone or whose collection left the workspace."""
    still_valid = SavedArticle.objects.filter(
        live(), collection__workspace=run.digest.workspace_id
    ).values_list("pk", flat=True)
    stale = run.items.filter(included=True).exclude(saved_article_id__in=list(still_valid))
    stale.update(included=False)


def queue(run: DigestRun) -> int:
    """Create one pending email per subscribed recipient; returns how many.

    A run with nothing left to send is marked skipped instead. Runs inside approve's
    transaction, after the run became `queued`.
    """
    drop_stale_items(run)
    if not run.items.filter(included=True).exists():
        DigestRun.objects.filter(pk=run.pk).update(status=Status.SKIPPED)
        run.status = Status.SKIPPED
        _advance_cursor(run)
        return 0
    emails = [
        OutboundEmail(run=run, recipient=recipient, email=recipient.contact.email)
        for recipient in _subscribed(run)
    ]
    OutboundEmail.objects.bulk_create(emails)
    _advance_cursor(run)
    record_event(
        "digest.sent",
        workspace=run.digest.workspace,
        payload={"digest_id": run.digest_id, "run_id": run.pk},
    )
    return len(emails)


def _subscribed(run: DigestRun):
    recipients = run.digest.recipients.filter(unsubscribed_at__isnull=True)
    return recipients.select_related("contact")


def _check_quota(run: DigestRun, now: datetime) -> None:
    """Raise QuotaExceeded when this run's emails do not fit in today's allowance (UTC)."""
    midnight = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    today = OutboundEmail.objects.filter(
        run__digest__workspace=run.digest.workspace_id, created_at__gte=midnight
    )
    adding = _subscribed(run).count()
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
