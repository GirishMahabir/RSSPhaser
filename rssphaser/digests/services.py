"""Creating, editing and deleting digests, and keeping them consistent with their collections."""

from datetime import datetime, time

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q, QuerySet
from django.utils import timezone
from django.utils.translation import gettext as _

from rssphaser.accounts.models import Workspace
from rssphaser.core.audit import AuditAction, record
from rssphaser.core.name_keys import validate_name_key_fits
from rssphaser.core.quotas import check_room
from rssphaser.digests import schedule as schedule_module
from rssphaser.digests.models import Contact, Digest, DigestRecipient
from rssphaser.library.models import Collection


def _refuse_foreign(rows, workspace: Workspace, message: str) -> None:
    """A digest only uses what its own workspace owns."""
    if any(row.workspace_id != workspace.pk for row in rows):
        raise ValidationError(message)


def _active_recipient_count(digest: Digest | None, recipients: list[Contact]) -> int:
    """Contacts that would receive mail: an unsubscribed one never does, so it takes no room."""
    unsubscribed = set()
    if digest is not None:
        rows = digest.recipients.filter(unsubscribed_at__isnull=False)
        unsubscribed = set(rows.values_list("contact_id", flat=True))
    return len([contact for contact in recipients if contact.pk not in unsubscribed])


def _validate(workspace, digest, name, collections, recipients) -> None:
    validate_name_key_fits(Digest, name)
    _refuse_foreign(
        collections, workspace, _("A digest can only use its own workspace's collections.")
    )
    _refuse_foreign(
        recipients, workspace, _("A digest can only be sent to its own workspace's contacts.")
    )
    if digest is None:
        check_room("digests", used=Digest.objects.filter(workspace=workspace).count())
    check_room("recipients", used=0, adding=_active_recipient_count(digest, recipients))


def _sync_recipients(digest: Digest, contacts: list[Contact]) -> None:
    """Keep the rows of contacts that stay, and the rows of those who unsubscribed even when
    unticked: deleting one would let a later tick silently resubscribe the person. Only the
    unsubscribe link can clear that state."""
    wanted = {contact.pk for contact in contacts}
    unticked = digest.recipients.exclude(contact_id__in=wanted)
    unticked.filter(unsubscribed_at__isnull=True).delete()
    existing = set(digest.recipients.values_list("contact_id", flat=True))
    DigestRecipient.objects.bulk_create(
        DigestRecipient(digest=digest, contact_id=contact_id) for contact_id in wanted - existing
    )


def _compute_next_run(digest: Digest, now: datetime) -> datetime | None:
    if not digest.enabled:
        return None
    return schedule_module.next_run_after(schedule_module.Schedule.of(digest), now)


def save_digest(
    workspace: Workspace,
    *,
    digest: Digest | None = None,
    name: str,
    collections: list[Collection],
    recipients: list[Contact],
    schedule: str,
    send_time: time,
    weekday: int,
    day_of_month: int,
    time_zone: str,
    mode: str,
    subject: str,
    intro: str,
    include_summaries: bool,
    reply_to,
    now: datetime | None = None,
) -> Digest:
    """Create the digest, or update `digest`. Raises ValidationError (QuotaExceeded among them)
    when a collection or contact is not the workspace's or a limit is reached."""
    collections = list(collections)
    recipients = list(recipients)
    _validate(workspace, digest, name, collections, recipients)
    digest = digest or Digest(workspace=workspace)
    digest.name = name
    digest.schedule = schedule
    digest.send_time = send_time
    digest.weekday = weekday
    digest.day_of_month = day_of_month
    digest.time_zone = time_zone
    digest.mode = mode
    digest.subject = subject
    digest.intro = intro
    digest.include_summaries = include_summaries
    digest.reply_to = reply_to
    digest.next_run_at = _compute_next_run(digest, now or timezone.now())
    with transaction.atomic():
        digest.save()
        digest.collections.set(collections)
        _sync_recipients(digest, recipients)
    return digest


def delete_digest(digest: Digest, *, request) -> None:
    """Delete a digest with its runs and outbox. The audit target is the id, never the name."""
    pk = digest.pk
    workspace = digest.workspace
    digest.delete()
    record(AuditAction.DIGEST_DELETED, request=request, target=f"digest:{pk}", workspace=workspace)


def set_enabled(digest: Digest, enabled: bool, *, now: datetime | None = None) -> None:
    """Turning a digest back on forgets why it was off and schedules its next run. A digest
    without a collection has nothing to send, so it cannot be turned on."""
    if enabled and not digest.collections.exists():
        raise ValidationError(_("Add a collection to this digest before turning it on."))
    digest.enabled = enabled
    if enabled:
        digest.disabled_reason = ""
    digest.next_run_at = _compute_next_run(digest, now or timezone.now())
    digest.save(update_fields=["enabled", "disabled_reason", "next_run_at"])


def digests_using(collection: Collection) -> QuerySet[Digest]:
    return Digest.objects.filter(collections=collection)


def _disable(digest: Digest, reason: str) -> None:
    digest.enabled = False
    digest.disabled_reason = reason
    digest.next_run_at = None
    digest.save(update_fields=["enabled", "disabled_reason", "next_run_at"])


def collection_leaving(
    collection: Collection, *, reason: str, disable_all: bool, **_signal
) -> None:
    """Receiver of the library's `collection_leaving` signal. The collection stops being used by
    the digests of its current workspace. A digest left with no collection is disabled; so is
    every digest when `disable_all` (a transfer), so that nobody is mailed unexpectedly."""
    leaving = digests_using(collection).filter(workspace_id=collection.workspace_id)
    for digest in leaving:
        digest.collections.remove(collection)
        if disable_all or not digest.collections.exists():
            _disable(digest, reason)


def digests_with_status(workspace: Workspace) -> QuerySet[Digest]:
    """The workspace's digests by name, each with ``recipient_count`` and ``draft_count``."""
    return (
        Digest.objects.filter(workspace=workspace)
        .annotate(
            recipient_count=Count("recipients", distinct=True),
            draft_count=Count("runs", filter=Q(runs__status="draft"), distinct=True),
        )
        .order_by("name_key", "pk")
    )


def schedule_words(digest: Digest) -> str:
    return schedule_module.describe(schedule_module.Schedule.of(digest))


def mark_unsubscribed(recipient: DigestRecipient, *, now: datetime | None = None) -> None:
    """Stop mailing this recipient. The row stays, so unticking and re-ticking cannot undo it.

    The update is conditional, so a second request keeps the time of the first.
    """
    DigestRecipient.objects.filter(pk=recipient.pk, unsubscribed_at__isnull=True).update(
        unsubscribed_at=now or timezone.now()
    )
