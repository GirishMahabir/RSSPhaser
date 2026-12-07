from allauth.mfa.models import Authenticator
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.translation import gettext as _

from rssphaser.accounts.forms import AdminUserChangeForm, InviteUserForm
from rssphaser.accounts.invitations import invite_user
from rssphaser.accounts.models import User, Workspace, WorkspaceMember
from rssphaser.core.audit import AuditAction, record
from rssphaser.core.audit_recorders import second_factor_detail


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    form = AdminUserChangeForm
    fieldsets = (
        *BaseUserAdmin.fieldsets,
        ("Preferences", {"fields": ("display_name", "time_zone")}),
    )
    list_display = ("username", "email", "display_name", "is_staff")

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
    list_display = ("name", "slug", "kind", "personal_owner")
    readonly_fields = ("kind", "personal_owner")
    inlines = [WorkspaceMemberInline]
    actions = None  # no bulk delete: a personal workspace goes only with its user

    def has_add_permission(self, request):
        # Workspaces are created automatically; kind and owner are read-only here.
        return False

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

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    # allauth's removal signal is not sent for admin deletions, so they are recorded here.
    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        _record_removal(request, obj)

    def delete_queryset(self, request, queryset):
        removed = list(queryset.select_related("user"))
        super().delete_queryset(request, queryset)
        for authenticator in removed:
            _record_removal(request, authenticator)


def _record_removal(request, authenticator):
    """The administrator is the actor; the user who lost the second factor is the target."""
    record(
        AuditAction.SECOND_FACTOR_REMOVED,
        request=request,
        target=authenticator.user.get_username(),
        detail=second_factor_detail(authenticator),
    )
