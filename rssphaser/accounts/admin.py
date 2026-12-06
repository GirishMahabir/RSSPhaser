from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from rssphaser.accounts.models import User, Workspace, WorkspaceMember


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    fieldsets = (
        *BaseUserAdmin.fieldsets,
        ("Preferences", {"fields": ("display_name", "time_zone")}),
    )
    list_display = ("username", "email", "display_name", "is_staff")


class WorkspaceMemberInline(admin.TabularInline):
    model = WorkspaceMember
    extra = 0


@admin.register(Workspace)
class WorkspaceAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "kind", "personal_owner")
    readonly_fields = ("kind", "personal_owner")
    inlines = [WorkspaceMemberInline]

    def has_add_permission(self, request):
        # Workspaces are created automatically; kind and owner are read-only here.
        return False
