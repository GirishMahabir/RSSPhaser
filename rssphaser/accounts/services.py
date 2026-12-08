from allauth.account.models import EmailAddress
from allauth.mfa.models import Authenticator
from allauth.usersessions.models import UserSession
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils.text import slugify

from rssphaser.accounts.models import User, Workspace, WorkspaceMember
from rssphaser.core.audit import AuditAction, record, second_factor_detail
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


def reset_second_factor(user: User, *, request=None, via: str = "") -> int:
    """Remove all of the user's second factors, as for a lost app; returns how many there were."""
    removed = list(Authenticator.objects.filter(user=user))
    Authenticator.objects.filter(user=user).delete()
    record_removals(removed, request=request, via=via)
    return len(removed)


def record_removals(removed: list[Authenticator], *, request=None, via: str = "") -> None:
    """What allauth's own deactivation does and deletions from the admin or the shell bypass:
    no signal is sent, so each removal is recorded here, and recovery codes left without an
    app are dropped."""
    for authenticator in removed:
        _record_removal(authenticator, request=request, via=via)
    for user in {authenticator.user for authenticator in removed}:
        _remove_dangling_recovery_codes(user, request=request, via=via)


def _remove_dangling_recovery_codes(user: User, *, request, via: str) -> None:
    # Recovery codes stand in for the app; kept after a reset of a lost app, an old code
    # would still pass the second factor once a new app is set up.
    remaining = Authenticator.objects.filter(user=user)
    if remaining.exclude(type=Authenticator.Type.RECOVERY_CODES).exists():
        return
    for codes in remaining:
        codes.delete()
        _record_removal(codes, request=request, via=via)


def _record_removal(authenticator: Authenticator, *, request, via: str) -> None:
    """The person acting is the actor, when there is one; the user who lost the second factor
    is the target. ``via`` names the way in when it is not a page of the site."""
    detail = second_factor_detail(authenticator)
    if via:
        detail["via"] = via
    record(
        AuditAction.SECOND_FACTOR_REMOVED,
        request=request,
        target=authenticator.user.get_username(),
        detail=detail,
    )
