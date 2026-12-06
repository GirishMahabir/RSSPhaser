from django.contrib import admin

from rssphaser.core.models import Event, InstanceSettings


@admin.register(InstanceSettings)
class InstanceSettingsAdmin(admin.ModelAdmin):
    def get_queryset(self, request):
        InstanceSettings.get()
        return super().get_queryset(request)

    def has_add_permission(self, request):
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
