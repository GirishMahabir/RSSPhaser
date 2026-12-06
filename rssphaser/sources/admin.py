from urllib.parse import urlsplit

from django.contrib import admin

from rssphaser.sources.models import Source


def masked_url(url: str) -> str:
    """The address without credentials, and with the query string replaced by ``?…``."""
    if not url:
        return ""
    parts = urlsplit(url)
    host_and_port = parts.netloc.rpartition("@")[2]
    masked = f"{parts.scheme}://{host_and_port}{parts.path}"
    if parts.query:
        masked += "?…"
    return masked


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
