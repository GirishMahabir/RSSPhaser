from typing import NamedTuple

from allauth.mfa.models import Authenticator
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin.options import ActionLocation
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from rssphaser.accounts.forms import AdminUserChangeForm, InviteUserForm
from rssphaser.accounts.invitations import invite_user, renew_invitation
from rssphaser.accounts.models import User, Workspace, WorkspaceMember
from rssphaser.accounts.services import (
    deactivate_user,
    reactivate_user,
    record_removals,
    record_role_change,
    store_verified_email,
)
from rssphaser.core.audit import AuditAction, record
from rssphaser.digests.models import Digest
from rssphaser.library.models import Collection


def _is_requester(request, user):
    """Deactivating yourself would lock the instance out of its own administrator."""
    return user.pk == request.user.pk


class _Owned(NamedTuple):
    collections: int
    digests: int

    def __bool__(self):
        return bool(self.collections or self.digests)


def _owned_things(user) -> _Owned:
    """The collections and digests of the user's personal workspace: what deleting the account
    would take. Counted once per user object: the change page asks for it several times."""
    if not hasattr(user, "owned_things"):
        user.owned_things = _Owned(
            collections=Collection.objects.filter(workspace__personal_owner=user).count(),
            digests=Digest.objects.filter(workspace__personal_owner=user).count(),
        )
    return user.owned_things


def _owned_notice(owned: _Owned) -> str:
    fragments = []
    if owned.collections:
        fragments.append(
            ngettext("%(count)d collection", "%(count)d collections", owned.collections)
            % {"count": owned.collections}
        )
    if owned.digests:
        fragments.append(
            ngettext("%(count)d digest", "%(count)d digests", owned.digests)
            % {"count": owned.digests}
        )
    if len(fragments) == 2:
        things = _("%(first)s and %(second)s") % {"first": fragments[0], "second": fragments[1]}
    else:
        things = fragments[0]
    return _("Transfer or delete this user's %(things)s before deleting the account.") % {
        "things": things
    }


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    form = AdminUserChangeForm
    fieldsets = (
        *BaseUserAdmin.fieldsets,
        ("Preferences", {"fields": ("display_name", "time_zone")}),
    )
    list_display = ("username", "email", "display_name", "is_staff", "is_active")
    actions = ["deactivate_users", "reactivate_users", "new_invitation_link"]
    role_fields = ("is_staff", "is_superuser")
    readonly_fields = ("collections_notice",)

    def get_actions(self, request, action_location=ActionLocation.CHANGE_LIST):
        # Bulk delete would skip the one-user-at-a-time check of the collections and digests
        # a user owns.
        actions = super().get_actions(request, action_location)
        actions.pop("delete_selected", None)
        return actions

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        if obj is not None and _owned_things(obj):
            return (*fieldsets, (None, {"fields": ("collections_notice",)}))
        return fieldsets

    @admin.display(description=_("Collections and digests"))
    def collections_notice(self, obj):
        return _owned_notice(_owned_things(obj))

    def has_delete_permission(self, request, obj=None):
        # Deleting the user deletes the personal workspace and every collection and digest in
        # it, which shared readers and editors would lose without warning.
        if obj is not None and _owned_things(obj):
            return False
        return super().has_delete_permission(request, obj)

    @admin.action(description=_("Deactivate selected users and revoke their feed links"))
    def deactivate_users(self, request, queryset):
        users = [u for u in queryset.filter(is_active=True) if not _is_requester(request, u)]
        for user in users:
            deactivate_user(user, request=request)
        self.message_user(
            request, _("%(count)d user(s) deactivated.") % {"count": len(users)}, messages.SUCCESS
        )

    @admin.action(description=_("Reactivate selected users"))
    def reactivate_users(self, request, queryset):
        users = queryset.filter(is_active=False)
        for user in users:
            reactivate_user(user, request=request)
        self.message_user(
            request, _("%(count)d user(s) reactivated.") % {"count": len(users)}, messages.SUCCESS
        )

    @admin.action(description=_("New invitation link (for a user who has not set a password)"))
    def new_invitation_link(self, request, queryset):
        user = queryset.first() if queryset.count() == 1 else None
        if user is None or user.has_usable_password():
            self.message_user(
                request,
                _("Choose one user who has not set a password yet."),
                messages.ERROR,
            )
            return None
        invitation = renew_invitation(user, invited_by=request.user, request=request)
        change_url = reverse("admin:accounts_user_change", args=[user.pk])
        return self._invite_page(request, invitation=invitation, change_url=change_url)

    def save_model(self, request, obj, form, change):
        active_changed = "is_active" in form.changed_data
        if active_changed and not obj.is_active and _is_requester(request, obj):
            obj.is_active = True  # keep the account usable; saved below with the other edits
            active_changed = False
            self.message_user(
                request,
                _("You cannot deactivate yourself: ask another administrator."),
                messages.ERROR,
            )
        super().save_model(request, obj, form, change)
        if not change:
            return
        if "email" in form.changed_data:
            # allauth signs in and resets passwords by the addresses on record: the new one
            # replaces the old, which must stop leading to this user.
            store_verified_email(obj)
        if active_changed:
            self._apply_active_change(request, obj)
        changed_roles = [name for name in self.role_fields if name in form.changed_data]
        if changed_roles:
            record_role_change(obj, changed_roles, request=request)

    def _apply_active_change(self, request, user):
        """The "Active" box does what the actions do: audit entry, sessions, feed links."""
        if user.is_active:
            reactivate_user(user, request=request)
        else:
            deactivate_user(user, request=request)

    def log_change(self, request, obj, message):
        # The admin's own "change password" form sends no allauth signal, so record it here.
        super().log_change(request, obj, message)
        if request.resolver_match.url_name == "auth_user_password_change":
            record(AuditAction.PASSWORD_CHANGED, request=request, target=obj.get_username())

    def delete_model(self, request, obj):
        username = obj.get_username()  # the name is gone once the row is
        super().delete_model(request, obj)
        record(AuditAction.USER_DELETED, request=request, target=username)

    def add_view(self, request, form_url="", extra_context=None):
        """Replace the "add user" page with an invitation: people choose their own password."""
        if not self.has_add_permission(request):
            raise PermissionDenied
        form = InviteUserForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            invitation = invite_user(**form.cleaned_data, invited_by=request.user, request=request)
            return self._after_invitation(request, invitation)
        return self._invite_page(request, form=form)

    def _after_invitation(self, request, invitation):
        change_url = reverse("admin:accounts_user_change", args=[invitation.user.pk])
        if invitation.emailed:
            self.message_user(
                request,
                _("An invitation was emailed to %(email)s.") % {"email": invitation.user.email},
                messages.SUCCESS,
            )
            return HttpResponseRedirect(change_url)
        return self._invite_page(request, invitation=invitation, change_url=change_url)

    def _invite_page(self, request, **context):
        context |= {
            **self.admin_site.each_context(request),
            "title": _("Invite a user"),
            "opts": self.model._meta,
            "valid_days": settings.PASSWORD_RESET_TIMEOUT // 86400,
        }
        return TemplateResponse(request, "admin/accounts/user/invite.html", context)


def _is_personal(workspace):
    return workspace is not None and workspace.kind == Workspace.Kind.PERSONAL


class WorkspaceMemberInline(admin.TabularInline):
    model = WorkspaceMember
    extra = 0

    # A personal workspace has exactly one member, its owner, for as long as the user exists.
    def has_add_permission(self, request, obj=None):
        return not _is_personal(obj) and super().has_add_permission(request, obj)

    def has_change_permission(self, request, obj=None):
        return not _is_personal(obj) and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return not _is_personal(obj) and super().has_delete_permission(request, obj)


@admin.register(Workspace)
class WorkspaceAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "kind", "personal_owner", "digests_paused")
    readonly_fields = ("kind", "personal_owner", "logo_type", "logo_hash")
    inlines = [WorkspaceMemberInline]
    actions = None  # no bulk delete: a personal workspace goes only with its user

    def has_add_permission(self, request):
        # Workspaces are created automatically; kind and owner are read-only here.
        return False

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if "digests_paused" in form.changed_data:
            record(
                AuditAction.WORKSPACE_SENDING_PAUSED,
                request=request,
                target=f"workspace:{obj.pk}",
                workspace=obj,
                detail={"paused": obj.digests_paused},
            )

    def has_delete_permission(self, request, obj=None):
        # A personal workspace goes only with its user. Django also asks this when deleting a
        # user (the workspace is deleted with it), so only the workspace's own views refuse.
        match = request.resolver_match
        own_view = match is not None and (match.url_name or "").startswith("accounts_workspace_")
        if _is_personal(obj) and own_view:
            return False
        return super().has_delete_permission(request, obj)


# allauth's own admin shows an authenticator's data, which holds the app secret and the
# recovery-code seed in the clear: whoever can open it could pass that user's second factor.
admin.site.unregister(Authenticator)


@admin.register(Authenticator)
class AuthenticatorAdmin(admin.ModelAdmin):
    """Lists second factors without their secrets; deleting one resets a lost device."""

    list_display = ("user", "type", "created_at", "last_used_at")
    list_filter = ("type",)
    fields = ("user", "type", "created_at", "last_used_at")
    raw_id_fields = ("user",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        record_removals([obj], request=request)

    def delete_queryset(self, request, queryset):
        removed = list(queryset.select_related("user"))
        super().delete_queryset(request, queryset)
        record_removals(removed, request=request)
