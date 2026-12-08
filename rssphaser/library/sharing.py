"""Sharing a collection with other users, and handing it over to one of them.

Only an owner of the collection reaches these functions (the views check that). Every access
grant is audited: sharing, a role change, unsharing and a transfer.
"""

from typing import NamedTuple

from django.db import transaction
from django.db.models import Q
from django.urls import reverse
from django.utils.translation import gettext as _

from rssphaser.accounts.models import User, WorkspaceMember, fold
from rssphaser.accounts.services import ensure_personal_workspace
from rssphaser.core import mail
from rssphaser.core.audit import AuditAction, record
from rssphaser.core.services import record_event
from rssphaser.library.models import AutoSaveRule, Collection, CollectionShare
from rssphaser.library.signals import collection_leaving


class SharingError(Exception):
    """A refusal whose message is fit to show to the user."""


def _find_active_user(identifier: str) -> User:
    """A username or an email address, compared exactly but ignoring case. An inactive user is
    treated as unknown, so the answer does not reveal who has an account."""
    key = fold(identifier)
    if not key:
        raise SharingError(_("No active user has that name or address."))
    user = User.objects.filter(Q(username_key=key) | Q(email_key=key), is_active=True).first()
    if user is None:
        raise SharingError(_("No active user has that name or address."))
    return user


def _refuse_workspace_member(collection: Collection, user: User) -> None:
    """A member already has a role through the workspace; a share could only mislead."""
    if WorkspaceMember.objects.filter(workspace_id=collection.workspace_id, user=user).exists():
        raise SharingError(_("This user already has access through the workspace."))


def _audit_detail(share: CollectionShare) -> dict:
    return {"collection": share.collection_id, "role": share.role}


def _audit_target(collection: Collection) -> str:
    """Collection names are often a client's, so the audit log names the collection by its id."""
    return f"collection {collection.pk}"


def _record_share(action: str, share: CollectionShare, request) -> None:
    record(
        action,
        request=request,
        target=f"{share.user.get_username()} on {_audit_target(share.collection)}",
        workspace=share.collection.workspace,
        detail=_audit_detail(share),
    )


def share(collection: Collection, identifier: str, role: str, *, request) -> CollectionShare:
    """Give the user `role` on the collection, or change the role they already have."""
    user = _find_active_user(identifier)
    _refuse_workspace_member(collection, user)
    with transaction.atomic():
        share_row, created = CollectionShare.objects.update_or_create(
            collection=collection, user=user, defaults={"role": role}
        )
        action = AuditAction.COLLECTION_SHARED if created else AuditAction.COLLECTION_SHARE_CHANGED
        _record_share(action, share_row, request)
        record_event(
            "collection.shared",
            workspace=ensure_personal_workspace(user),
            payload={"collection": collection.pk, "name": collection.name, "role": role},
        )
    return share_row


def set_role(share_row: CollectionShare, role: str, *, request) -> None:
    share_row.role = role
    with transaction.atomic():
        share_row.save(update_fields=["role"])
        _record_share(AuditAction.COLLECTION_SHARE_CHANGED, share_row, request)


def unshare(share_row: CollectionShare, *, request) -> None:
    with transaction.atomic():
        share_row.delete()
        _record_share(AuditAction.COLLECTION_UNSHARED, share_row, request)


def _refuse_name_clash(collection: Collection, target_workspace) -> None:
    clash = Collection.objects.filter(workspace=target_workspace, name_key=collection.name_key)
    if clash.exists():
        raise SharingError(
            _("The new owner already has a collection with this name. Rename this one first.")
        )


def _delete_rules_of(workspace, collection: Collection) -> None:
    """The old workspace's rules must stop feeding a collection it no longer owns. They are
    deleted, not handed over: the new owner's wordlists are their own."""
    AutoSaveRule.objects.filter(workspace=workspace, target=collection).delete()


def _move_collection(collection: Collection, new_owner: User, acting_user: User) -> None:
    old_workspace = collection.workspace
    new_workspace = ensure_personal_workspace(new_owner)
    _refuse_name_clash(collection, new_workspace)
    # Before the workspace changes: the old owner's digests must never follow the collection.
    collection_leaving.send(
        sender=Collection,
        collection=collection,
        reason=_("Its collection was handed over to another workspace."),
        disable_all=True,
    )
    collection.workspace = new_workspace
    collection.save(update_fields=["workspace"])
    CollectionShare.objects.filter(collection=collection, user=new_owner).delete()
    CollectionShare.objects.update_or_create(
        collection=collection, user=acting_user, defaults={"role": CollectionShare.Role.EDITOR}
    )
    _delete_rules_of(old_workspace, collection)


def _record_transfer(collection, old_workspace, new_workspace, request) -> None:
    record(
        AuditAction.COLLECTION_TRANSFERRED,
        request=request,
        target=_audit_target(collection),
        workspace=old_workspace,
        detail={"collection": collection.pk, "to_workspace": new_workspace.pk},
    )
    payload = {"collection": collection.pk, "name": collection.name}
    for workspace in (old_workspace, new_workspace):
        record_event("collection.transferred", workspace=workspace, payload=payload)


def _collection_link(user: User, collection: Collection) -> str:
    """Each user opens the collection through their own personal workspace."""
    slug = ensure_personal_workspace(user).slug
    return mail.absolute_url(reverse("collection_detail", args=[slug, collection.pk]))


class _Email(NamedTuple):
    address: str
    title: str
    text: str


def _transfer_emails(collection: Collection, old_owner: User, new_owner: User) -> list[_Email]:
    """The email to send to each user; a user without an address gets none. Built inside the
    transaction so that nothing can fail after the commit."""
    name = collection.name
    new_text = _("You now own the collection %(name)s.\n\n%(link)s") % {
        "name": name,
        "link": _collection_link(new_owner, collection),
    }
    old_text = _(
        "You no longer own the collection %(name)s. You can still edit it.\n\n%(link)s"
    ) % {
        "name": name,
        "link": _collection_link(old_owner, collection),
    }
    emails = [
        _Email(new_owner.email, _("A collection was handed over to you"), new_text),
        _Email(old_owner.email, _("You handed over a collection"), old_text),
    ]
    return [email for email in emails if email.address]


def _send_all(emails: list[_Email]) -> None:
    """`mail.send` logs a failed send and never raises, so a failure here cannot undo the
    transfer or break the request."""
    for email in emails:
        mail.send(email.title, email.text, to=[email.address])


def transfer(collection: Collection, new_owner: User, *, request) -> None:
    """Hand the collection to an active user it is shared with; the previous owner stays an
    editor."""
    acting_user = request.user
    old_workspace = collection.workspace
    shares = CollectionShare.objects.filter(collection=collection, user=new_owner)
    if not new_owner.is_active or not shares.exists():
        raise SharingError(_("A collection can only be handed over to a user it is shared with."))
    with transaction.atomic():
        _move_collection(collection, new_owner, acting_user)
        _record_transfer(collection, old_workspace, collection.workspace, request)
        emails = _transfer_emails(collection, acting_user, new_owner)
        # After the commit, so nobody is told about a transfer that was rolled back.
        transaction.on_commit(lambda: _send_all(emails))
