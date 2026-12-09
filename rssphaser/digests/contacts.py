"""The workspace address book: the people digests are sent to."""

from django.db import transaction
from django.db.models import Count, Q, QuerySet

from rssphaser.core.audit import AuditAction, record
from rssphaser.core.quotas import check_room
from rssphaser.digests.models import Contact, OutboundEmail


def create_contact(workspace, *, name: str, email: str, organization: str = "") -> Contact:
    """Add a contact; raises QuotaExceeded when the workspace has all the contacts it may have."""
    check_room("contacts", used=Contact.objects.filter(workspace=workspace).count())
    return Contact.objects.create(
        workspace=workspace, name=name, email=email, organization=organization
    )


def update_contact(contact: Contact, *, name: str, email: str, organization: str) -> None:
    contact.name = name
    contact.email = email
    contact.organization = organization
    contact.save(update_fields=["name", "email", "organization"])


def delete_contact(contact: Contact, *, request) -> None:
    """Delete a contact; the database removes it from every digest. Its outbox rows stay as
    delivery history, but lose the address: nothing personal is kept. That includes rows
    already unlinked by unticking the recipient: they are found by the workspace and the
    address, which is unique per workspace. The audit target is the id: never a name or an
    address."""
    pk = contact.pk
    workspace = contact.workspace
    with transaction.atomic():
        rows = OutboundEmail.objects.filter(run__digest__workspace=workspace)
        rows.filter(Q(email__iexact=contact.email) | Q(recipient__contact=contact)).update(email="")
        contact.delete()
    record(
        AuditAction.CONTACT_DELETED, request=request, target=f"contact:{pk}", workspace=workspace
    )


def contacts_with_status(workspace) -> QuerySet[Contact]:
    """The workspace's contacts by name, each with ``digest_count`` (digests it is on) and
    ``unsubscribed_count`` (of those, the ones it unsubscribed from). One query."""
    return (
        Contact.objects.filter(workspace=workspace)
        .annotate(
            digest_count=Count("digest_recipients"),
            unsubscribed_count=Count(
                "digest_recipients", filter=Q(digest_recipients__unsubscribed_at__isnull=False)
            ),
        )
        .order_by("name", "pk")
    )
