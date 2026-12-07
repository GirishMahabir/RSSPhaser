from django.contrib import admin

from rssphaser.core.audit import AuditAction, record
from rssphaser.core.models import AuditEntry, Event, InstanceSettings


@admin.register(InstanceSettings)
class InstanceSettingsAdmin(admin.ModelAdmin):
    def get_queryset(self, request):
        InstanceSettings.get()
        return super().get_queryset(request)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if form.changed_data:
            # Field names only: values could hold anything an administrator typed.
            record(
                AuditAction.INSTANCE_SETTINGS_CHANGED,
                request=request,
                detail={"fields": form.changed_data},
            )


@admin.register(AuditEntry)
class AuditEntryAdmin(admin.ModelAdmin):
    list_display = ("created_at", "action", "actor_label", "target", "workspace", "ip")
    list_filter = ("action", "created_at")
    search_fields = ("actor_label", "target")
    date_hierarchy = "created_at"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ("kind", "workspace", "created_at", "processed_at")
    list_filter = ("kind",)
    # Read-only, but deletable: Event cascades from Workspace, and the admin asks this admin
    # whether the related events may go when a workspace or user is deleted.
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
