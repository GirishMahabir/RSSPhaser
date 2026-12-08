from allauth.account.models import EmailAddress
from allauth.usersessions.models import UserSession
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils.text import slugify

from rssphaser.accounts.models import User, Workspace, WorkspaceMember
from rssphaser.core.audit import AuditAction, record
from rssphaser.feeds.models import FeedLink
from rssphaser.feeds.services import revoke
from rssphaser.filtering.services import ensure_general_list


def unique_workspace_slug(base: str) -> str:
    slug = slugify(base)[:50] or "workspace"
    candidate, n = slug, 1
    while Workspace.objects.filter(slug=candidate).exists():
        n += 1
        candidate = f"{slug}-{n}"
    return candidate


def user_workspaces(user: User) -> QuerySet[Workspace]:
    """The workspaces ``user`` belongs to, by name."""
    return Workspace.objects.filter(memberships__user=user).order_by("name")


def ensure_personal_workspace(user: User) -> Workspace:
    with transaction.atomic():
        workspace = Workspace.objects.filter(personal_owner=user).first()
        if workspace is None:
            name = user.display_name or user.username
            workspace = Workspace.objects.create(
                kind=Workspace.Kind.PERSONAL,
                name=name,
                slug=unique_workspace_slug(name),
                personal_owner=user,
            )
        WorkspaceMember.objects.get_or_create(
            workspace=workspace, user=user, defaults={"role": WorkspaceMember.Role.OWNER}
        )
        ensure_general_list(workspace)
        return workspace


def store_verified_email(user: User) -> None:
    """Make the address an administrator supplied the user's verified primary address.

    It came from the administrator, not from the user, so no confirmation link is needed. It
    replaces the previous primary address, which must stop leading to this user; the user's
    other addresses stay.
    """
    replaced = Q(primary=True) | Q(email__iexact=user.email)
    EmailAddress.objects.filter(user=user).filter(replaced).delete()
    if user.email:
        EmailAddress.objects.create(user=user, email=user.email, primary=True, verified=True)


def deactivate_user(user: User, *, request=None) -> None:
    """Stop the user signing in, end their sessions and revoke their feed links.

    Sessions must end now: a session left behind would work again after reactivation. Feed links
    would otherwise keep working until the next poll of the inbox.
    """
    with transaction.atomic():
        user.is_active = False
        user.save(update_fields=["is_active"])
        _end_sessions(user)
        for link in FeedLink.objects.filter(user=user, revoked_at__isnull=True):
            revoke(link, request=request)
        record(AuditAction.USER_DEACTIVATED, request=request, target=user.get_username())


def reactivate_user(user: User, *, request=None) -> None:
    """Let the user sign in again. Revoked feed links stay revoked: they need new ones."""
    user.is_active = True
    user.save(update_fields=["is_active"])
    record(AuditAction.USER_REACTIVATED, request=request, target=user.get_username())


def _end_sessions(user: User) -> None:
    for session in UserSession.objects.filter(user=user):
        session.end()


def record_role_change(user: User, fields: list[str], *, request=None) -> None:
    """Note that the user's staff or superuser flag changed; only the field names are kept."""
    record(
        AuditAction.USER_ROLE_CHANGED,
        request=request,
        target=user.get_username(),
        detail={"fields": fields},
    )
