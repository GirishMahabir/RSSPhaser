from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from rssphaser.accounts.forms import AdminUserAddForm, AdminUserChangeForm
from rssphaser.accounts.models import User, Workspace, WorkspaceMember


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    form = AdminUserChangeForm
    add_form = AdminUserAddForm
    fieldsets = (
        *BaseUserAdmin.fieldsets,
        ("Preferences", {"fields": ("display_name", "time_zone")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": ("username", "email", "usable_password", "password1", "password2"),
            },
        ),
    )
    list_display = ("username", "email", "display_name", "is_staff")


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

    def has_add_permission(self, request):
        # Workspaces are created automatically; kind and owner are read-only here.
        return False

    def has_delete_permission(self, request, obj=None):
        # A personal workspace goes only with its user. Django also asks this when deleting a
        # user (the workspace is deleted with it), so only the workspace's own views refuse.
        match = request.resolver_match
        own_view = match is not None and match.url_name.startswith("accounts_workspace_")
        if _is_personal(obj) and own_view:
            return False
        return super().has_delete_permission(request, obj)

    def get_actions(self, request):
        actions = super().get_actions(request)
        actions.pop("delete_selected", None)
        return actions
