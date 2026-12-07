from django.contrib import admin

from rssphaser.sources.masking import masked_url
from rssphaser.sources.models import Source


@admin.register(Source)
class SourceAdmin(admin.ModelAdmin):
    list_display = ("kind", "shown_url", "last_status", "consecutive_failures", "last_polled_at")
    list_filter = ("kind", "last_status")
    actions = None
    fields = (
        "kind",
        "shown_url",
        "last_status",
        "last_error",
        "consecutive_failures",
        "last_polled_at",
        "next_poll_at",
        "last_duration_ms",
        "last_new_items",
        "skipped_by_flood_guard",
        "created_at",
    )
    readonly_fields = fields

    @admin.display(description="Address")
    def shown_url(self, source: Source) -> str:
        return masked_url(source.display_url)

    # Read-only, but deletable, so an administrator can remove a broken source.
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
