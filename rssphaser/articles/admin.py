from django.contrib import admin

from rssphaser.articles.models import VulnerabilityInfo


@admin.register(VulnerabilityInfo)
class VulnerabilityInfoAdmin(admin.ModelAdmin):
    """Read-only: the polls own these rows."""

    list_display = (
        "identifier",
        "kev_added_on",
        "kev_ransomware",
        "nvd_severity",
        "nvd_score",
        "github_severity",
        "updated_at",
    )
    search_fields = ("identifier",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
