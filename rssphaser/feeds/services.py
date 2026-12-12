import secrets
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.urls import reverse
from django.utils import timezone

from rssphaser.accounts.models import WorkspaceMember
from rssphaser.core.audit import AuditAction, record
from rssphaser.core.hashing import sha256_hex
from rssphaser.core.models import InstanceSettings
from rssphaser.core.quotas import check_room
from rssphaser.feeds.models import FeedLink

LAST_USED_UPDATE_INTERVAL = timedelta(hours=1)
# Where a just-created address waits, in the session, to be shown once.
NEW_URL_SESSION_KEY = "new_feed_link_url"


def hash_token(token: str) -> str:
    """The value stored and looked up for ``token``: the token itself is never kept."""
    return sha256_hex(token)


def feed_url(token: str) -> str:
    """The public address a reader subscribes to for ``token``."""
    base = settings.PUBLIC_BASE_URL.rstrip("/")
    return base + reverse("feed_rss", kwargs={"token": token})


def _new_token_link(user, workspace, label: str, **scope_fields) -> tuple[FeedLink, str]:
    """Create a link after the per-user quota check; the plain token is returned, never stored.

    Raises QuotaExceeded (a ValidationError) when the user has the most links allowed. The
    caller audits, inside its own transaction.
    """
    active_links = FeedLink.objects.filter(user=user, revoked_at__isnull=True)
    check_room("feed_links", used=active_links.count())
    token = secrets.token_urlsafe(32)
    link = FeedLink.objects.create(
        user=user, workspace=workspace, label=label, token_hash=hash_token(token), **scope_fields
    )
    return link, token


def create_feed_link(user, workspace, label: str, *, request=None) -> tuple[FeedLink, str]:
    """Create an inbox link and return it with its plain token, which is shown only once.

    The audit entry holds ids only: labels are never audited."""
    with transaction.atomic():
        link, token = _new_token_link(user, workspace, label)
        record(
            AuditAction.FEED_LINK_CREATED,
            request=request,
            actor=user,
            target=_link_target(link),
            workspace=workspace,
        )
    return link, token


def create_collection_feed_link(
    user, collection, label: str, *, request=None
) -> tuple[FeedLink, str]:
    """Create a link to one collection; the caller has checked the user owns it.

    The audit entry holds ids only: labels and collection names are never audited.
    """
    workspace = collection.workspace
    with transaction.atomic():
        link, token = _new_token_link(
            user, workspace, label, scope=FeedLink.Scope.COLLECTION, collection=collection
        )
        record(
            AuditAction.FEED_LINK_CREATED,
            request=request,
            actor=user,
            target=_link_target(link),
            workspace=workspace,
            detail=_link_detail(link),
        )
    return link, token


def _link_target(link: FeedLink) -> str:
    return f"feed_link:{link.pk}"


def _link_detail(link: FeedLink) -> dict:
    """A collection link names its collection by id; an inbox link has nothing more to say."""
    if link.collection_id is None:
        return {}
    return {"collection": link.collection_id}


def _still_valid(link: FeedLink) -> bool:
    """Whether the link's scope rules still hold. An inbox link has none beyond membership;
    a collection link needs collections on, its collection still in the link's workspace and
    its creator still managing that workspace."""
    if link.scope == FeedLink.Scope.INBOX:
        return True
    if not InstanceSettings.get().collections_enabled:
        return False
    if link.collection.workspace_id != link.workspace_id:
        return False
    return WorkspaceMember.objects.filter(
        workspace_id=link.workspace_id, user_id=link.user_id, role__in=WorkspaceMember.MANAGER_ROLES
    ).exists()


def resolve(token: str) -> FeedLink | None:
    """The active link for ``token``, or None when it is unknown or revoked, its user is
    inactive or no longer a member of its workspace, or its scope rules no longer hold."""
    link = (
        FeedLink.objects.select_related("workspace", "collection")
        .filter(
            token_hash=hash_token(token),
            revoked_at__isnull=True,
            user__is_active=True,
            workspace__memberships__user=F("user"),
        )
        .first()
    )
    if link is None or not _still_valid(link):
        return None
    _record_use(link)
    return link


def revoke(link: FeedLink, *, request=None) -> None:
    """Stop the link from working; revoking twice keeps the first time."""
    if link.revoked_at is None:
        link.revoked_at = timezone.now()
        with transaction.atomic():
            link.save(update_fields=["revoked_at"])
            _record_revoked(link, request)


def _record_revoked(link: FeedLink, request) -> None:
    # No actor is passed: `record` takes it from the request, because an administrator revoking
    # a user's links is not the owner.
    record(
        AuditAction.FEED_LINK_REVOKED,
        request=request,
        target=_link_target(link),
        workspace=link.workspace,
        detail=_link_detail(link),
    )


def revoke_collection_links(sender, collection, **_signal) -> None:
    """Receiver of the library's `collection_leaving` signal: a collection that is handed over
    or deleted stops being served, whoever made the links."""
    for link in collection.feed_links.filter(revoked_at__isnull=True).select_related("workspace"):
        revoke(link)


def _record_use(link: FeedLink) -> None:
    """Touch ``last_used_at`` at most once per hour, so feed polling does not write each time."""
    now = timezone.now()
    used_recently = link.last_used_at is not None and now - link.last_used_at < (
        LAST_USED_UPDATE_INTERVAL
    )
    if used_recently:
        return
    FeedLink.objects.filter(pk=link.pk).update(last_used_at=now)
    link.last_used_at = now
