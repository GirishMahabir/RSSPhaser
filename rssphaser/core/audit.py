"""The audit log: what is recorded, and the one function that records it."""

from django.db import models

from rssphaser.core.models import AuditEntry
from rssphaser.core.net import client_ip

TARGET_MAX_LENGTH = 255


class AuditAction(models.TextChoices):
    SIGN_IN = "sign_in"
    SIGN_IN_FAILED = "sign_in_failed"
    SIGN_OUT = "sign_out"
    PASSWORD_CHANGED = "password_changed"  # noqa: S105  (an action name, not a secret)
    PASSWORD_RESET = "password_reset"  # noqa: S105
    EMAIL_CHANGED = "email_changed"
    SECOND_FACTOR_ADDED = "second_factor_added"
    SECOND_FACTOR_REMOVED = "second_factor_removed"
    SECOND_FACTOR_FAILED = "second_factor_failed"
    RECOVERY_CODES_USED = "recovery_codes_used"
    USER_INVITED = "user_invited"
    INVITATION_LINK_CREATED = "invitation_link_created"
    USER_DEACTIVATED = "user_deactivated"
    USER_REACTIVATED = "user_reactivated"
    USER_DELETED = "user_deleted"
    USER_ROLE_CHANGED = "user_role_changed"
    INSTANCE_SETTINGS_CHANGED = "instance_settings_changed"
    FEED_LINK_CREATED = "feed_link_created"
    FEED_LINK_REVOKED = "feed_link_revoked"
    DATA_EXPORTED = "data_exported"
    TEST_EMAIL_SENT = "test_email_sent"
    V1_IMPORTED = "v1_imported"
    COLLECTION_SHARED = "collection_shared"
    COLLECTION_SHARE_CHANGED = "collection_share_changed"
    COLLECTION_UNSHARED = "collection_unshared"
    COLLECTION_TRANSFERRED = "collection_transferred"
    DIGEST_APPROVED = "digest_approved"
    DIGEST_SKIPPED = "digest_skipped"
    DIGEST_SENT_NOW = "digest_sent_now"
    DIGEST_TEST_SENT = "digest_test_sent"
    DIGEST_DELETED = "digest_deleted"
    CONTACT_DELETED = "contact_deleted"
    WORKSPACE_SENDING_PAUSED = "workspace_sending_paused"
    OUTBOUND_EMAIL_MARKED_SENT = "outbound_email_marked_sent"
    OUTBOUND_EMAIL_MARKED_FAILED = "outbound_email_marked_failed"


def record(
    action: str,
    *,
    request=None,
    actor=None,
    target: str = "",
    workspace=None,
    detail: dict | None = None,
) -> AuditEntry:
    """Add an entry. The actor defaults to the signed-in user of ``request``."""
    actor = actor or _signed_in_user(request)
    return AuditEntry.objects.create(
        action=action,
        actor=actor,
        actor_label=actor.get_username() if actor else "",
        target=target[:TARGET_MAX_LENGTH],
        workspace=workspace,
        ip=client_ip(request),
        detail=detail or {},
    )


def second_factor_detail(authenticator) -> dict:
    """The detail of a second-factor entry: the authenticator's type, never its secret."""
    return {"type": str(authenticator.type)}


def _signed_in_user(request):
    user = getattr(request, "user", None)
    return user if user is not None and user.is_authenticated else None
