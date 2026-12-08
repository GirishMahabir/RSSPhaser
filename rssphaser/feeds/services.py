import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from rssphaser.core.audit import AuditAction, record
from rssphaser.core.hashing import sha256_hex
from rssphaser.core.quotas import check_room
from rssphaser.feeds.models import FeedLink

LAST_USED_UPDATE_INTERVAL = timedelta(hours=1)


def hash_token(token: str) -> str:
    """The value stored and looked up for ``token``: the token itself is never kept."""
    return sha256_hex(token)


def create_feed_link(user, workspace, label: str, *, request=None) -> tuple[FeedLink, str]:
    """Create a link and return it with its plain token, which is shown only once.

    Raises QuotaExceeded (a ValidationError) when the user has the most links allowed.
    """
    active_links = FeedLink.objects.filter(user=user, revoked_at__isnull=True)
    check_room("feed_links", used=active_links.count())
    token = secrets.token_urlsafe(32)
    with transaction.atomic():
        link = FeedLink.objects.create(
            user=user, workspace=workspace, label=label, token_hash=hash_token(token)
        )
        record(
            AuditAction.FEED_LINK_CREATED,
            request=request,
            actor=user,
            target=label,
            workspace=workspace,
        )
    return link, token


def resolve(token: str) -> FeedLink | None:
    """The active link for ``token``, or None when it is unknown or revoked, or its user is
    inactive or no longer a member of its workspace."""
    link = (
        FeedLink.objects.select_related("workspace")
        .filter(
            token_hash=hash_token(token),
            revoked_at__isnull=True,
            user__is_active=True,
            workspace__memberships__user=F("user"),
        )
        .first()
    )
    if link is not None:
        _record_use(link)
    return link


def revoke(link: FeedLink, *, request=None) -> None:
    """Stop the link from working; revoking twice keeps the first time."""
    if link.revoked_at is None:
        link.revoked_at = timezone.now()
        with transaction.atomic():
            link.save(update_fields=["revoked_at"])
            record(
                AuditAction.FEED_LINK_REVOKED,
                request=request,
                target=link.label,
                workspace=link.workspace,
                # The actor is whoever made the request; an administrator revoking a user's
                # links is not the owner.
                detail={"owner": link.user.get_username()},
            )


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
