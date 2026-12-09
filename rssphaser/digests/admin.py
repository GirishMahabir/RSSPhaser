"""The administrator's page for emails held for review: close them as sent or failed.

An email is held when the scheduler stopped mid-send, so nobody knows whether it went out. The
page shows no content of the workspace, only ids, times and a masked address.
"""

from django.contrib import admin, messages
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from rssphaser.core.audit import AuditAction, record
from rssphaser.digests import outbox
from rssphaser.digests.models import OutboundEmail


def masked_address(address: str) -> str:
    """ "alice@example.test" as "a***@example.test"; an address without a name stays hidden."""
    name, at, domain = address.partition("@")
    return f"{name[:1]}***{at}{domain}"


@admin.register(OutboundEmail)
class OutboundEmailAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "run_id",
        "workspace_id",
        "shown_address",
        "attempts",
        "sending_started_at",
    )
    list_select_related = ("run__digest",)
    actions = ["mark_sent", "mark_failed"]
    # Closing a held email is for instance administrators (superusers) only: see the actions.
    # Only ids, times and the masked address are shown (never the error), and none is editable.
    fields = ("id", "run_id", "workspace_id", "shown_address", "attempts", "sending_started_at")
    readonly_fields = fields

    def get_queryset(self, request):
        return super().get_queryset(request).filter(status=OutboundEmail.Status.NEEDS_REVIEW)

    @admin.display(description=_("Workspace id"))
    def workspace_id(self, email: OutboundEmail) -> int:
        return email.run.digest.workspace_id

    @admin.display(description=_("Address"))
    def shown_address(self, email: OutboundEmail) -> str:
        return masked_address(email.email)

    def has_resolve_permission(self, request):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description=_("Mark as sent (it went out)"), permissions=["resolve"])
    def mark_sent(self, request, queryset):
        self._resolve(
            request, queryset, OutboundEmail.Status.SENT, AuditAction.OUTBOUND_EMAIL_MARKED_SENT
        )

    @admin.action(description=_("Mark as failed (it did not go out)"), permissions=["resolve"])
    def mark_failed(self, request, queryset):
        self._resolve(
            request,
            queryset,
            OutboundEmail.Status.FAILED,
            AuditAction.OUTBOUND_EMAIL_MARKED_FAILED,
            error=OutboundEmail.MARKED_FAILED_ERROR,
        )

    def _resolve(self, request, queryset, status, action, error=""):
        emails = list(queryset.select_related("run__digest__workspace"))
        resolved = outbox.resolve_held(emails, status=status, error=error)
        for email in resolved:
            record(
                action,
                request=request,
                target=f"outbound_email:{email.pk}",
                workspace=email.run.digest.workspace,
            )
        message = ngettext("%(count)d email closed.", "%(count)d emails closed.", len(resolved))
        self.message_user(request, message % {"count": len(resolved)}, messages.SUCCESS)
