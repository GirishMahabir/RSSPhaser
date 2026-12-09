from django.contrib import admin, messages
from django.template.response import TemplateResponse
from django.utils.translation import gettext as _

from rssphaser.core.audit import AuditAction, record
from rssphaser.core.email_check import EmailCheckError, send_test_email
from rssphaser.core.health import backup_too_old_reason, instance_health, polling_overdue_reason
from rssphaser.core.models import AuditEntry, Event, InstanceSettings


def health_view(request):
    """The instance health page; urls.py serves it at /admin/health/ behind the admin's login."""
    context = {
        **admin.site.each_context(request),
        "title": _("Instance health"),
        "report": instance_health(),
        "polling_overdue_reason": polling_overdue_reason(),
        "backup_too_old_reason": backup_too_old_reason(),
    }
    return TemplateResponse(request, "admin/health.html", context)


@admin.register(InstanceSettings)
class InstanceSettingsAdmin(admin.ModelAdmin):
    change_list_template = "admin/core/instancesettings/change_list.html"
    actions = ["send_test_email"]
    readonly_fields = ("scheduler_heartbeat_at",)
    fieldsets = (
        (_("Polling"), {"fields": ("poll_interval_minutes", "flood_guard_per_poll")}),
        (
            _("Retention"),
            {
                "fields": (
                    "retention_inbox_days",
                    "retention_inbox_max_items",
                    "recent_item_days",
                    "retention_audit_days",
                    "retention_email_log_days",
                    "retention_digest_runs_days",
                )
            },
        ),
        (
            _("Quotas (0 means unlimited)"),
            {
                "fields": (
                    "quota_subscriptions_per_workspace",
                    "quota_wordlists_per_workspace",
                    "quota_terms_per_list",
                    "quota_feed_links_per_user",
                    "quota_collections_per_workspace",
                    "quota_auto_save_rules_per_workspace",
                    "quota_contacts_per_workspace",
                    "quota_digests_per_workspace",
                    "quota_recipients_per_digest",
                    "quota_digest_emails_per_day",
                )
            },
        ),
        (_("Security"), {"fields": ("require_second_factor",)}),
        (
            _("Features"),
            {
                "fields": (
                    "adapter_rss_enabled",
                    "adapter_github_advisories_enabled",
                    "adapter_cisa_kev_enabled",
                    "adapter_nvd_enabled",
                    "collections_enabled",
                    "digests_enabled",
                    "legacy_feed_user",
                )
            },
        ),
        (_("Email"), {"fields": ("digest_sending_paused", "digest_emails_per_minute")}),
        (_("Scheduler"), {"fields": ("scheduler_heartbeat_at",)}),
    )

    @admin.action(description=_("Send a test email to myself"))
    def send_test_email(self, request, queryset):
        try:
            send_test_email(request.user)
        except EmailCheckError as error:
            self.message_user(request, str(error), messages.ERROR)
            return
        record(AuditAction.TEST_EMAIL_SENT, request=request)
        self.message_user(request, _("A test email was sent to you."), messages.SUCCESS)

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
