"""Core models: instance settings, domain events, the audit log and the scheduler lease.

The module must exist for Django to send post_migrate for this app; CoreConfig relies on that
signal to create the cache table.
"""

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from rssphaser.core.fields import ExactCharField


class InstanceSettings(models.Model):
    """Instance-wide settings: a single row, always pk=1."""

    poll_interval_minutes = models.PositiveIntegerField(
        default=15, validators=[MinValueValidator(1)]
    )
    # At least 1: a retention of 0 would delete everything at the next clean-up (v2 has no "off").
    retention_inbox_days = models.PositiveIntegerField(
        default=90, validators=[MinValueValidator(1)]
    )
    retention_inbox_max_items = models.PositiveIntegerField(
        default=5000, validators=[MinValueValidator(1)]
    )
    recent_item_days = models.PositiveIntegerField(default=7, validators=[MinValueValidator(1)])
    retention_audit_days = models.PositiveIntegerField(
        default=365, validators=[MinValueValidator(30)]
    )
    retention_email_log_days = models.PositiveIntegerField(
        default=180, validators=[MinValueValidator(30)]
    )
    retention_digest_runs_days = models.PositiveIntegerField(
        default=730, validators=[MinValueValidator(30)]
    )
    flood_guard_per_poll = models.PositiveIntegerField(default=200)
    legacy_feed_user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    adapter_rss_enabled = models.BooleanField(default=True)
    adapter_github_advisories_enabled = models.BooleanField(default=False)
    adapter_cisa_kev_enabled = models.BooleanField(default=False)
    adapter_nvd_enabled = models.BooleanField(default=False)
    collections_enabled = models.BooleanField(default=False)
    # Digests also need collections_enabled: always ask `digests_on`, never this field alone.
    digests_enabled = models.BooleanField(default=False)
    # The global kill switch: nothing is sent while it is on, and nothing is lost.
    digest_sending_paused = models.BooleanField(default=False)
    digest_emails_per_minute = models.PositiveIntegerField(
        default=60, validators=[MinValueValidator(1)]
    )
    require_second_factor = models.BooleanField(
        default=False,
        help_text=_("Administrators always need a second factor; this asks it of every user."),
    )
    # Quotas: 0 means unlimited.
    quota_subscriptions_per_workspace = models.PositiveIntegerField(default=200)
    quota_wordlists_per_workspace = models.PositiveIntegerField(default=50)
    quota_terms_per_list = models.PositiveIntegerField(default=500)
    quota_feed_links_per_user = models.PositiveIntegerField(default=20)
    quota_collections_per_workspace = models.PositiveIntegerField(default=100)
    quota_auto_save_rules_per_workspace = models.PositiveIntegerField(default=50)
    quota_contacts_per_workspace = models.PositiveIntegerField(default=500)
    quota_digests_per_workspace = models.PositiveIntegerField(default=20)
    quota_recipients_per_digest = models.PositiveIntegerField(default=50)
    quota_digest_emails_per_day = models.PositiveIntegerField(default=500)
    scheduler_heartbeat_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "instance settings"
        verbose_name_plural = "instance settings"

    def __str__(self):
        return "Instance settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def get(cls) -> "InstanceSettings":
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def digests_on(self) -> bool:
        """The one rule for "digests are on": they are built from collections, so with
        collections off digests are off too."""
        return self.collections_enabled and self.digests_enabled


class Event(models.Model):
    """A domain event, recorded for later processing."""

    kind = models.CharField(max_length=64)
    workspace = models.ForeignKey(
        "accounts.Workspace", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    payload = models.JSONField(default=dict)
    created_at = models.DateTimeField(default=timezone.now)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["processed_at", "created_at"], name="event_processed_created")
        ]

    def __str__(self):
        return f"{self.kind} #{self.pk}"


class AuditEntry(models.Model):
    """One security-relevant action. Rows are only added; the actor is kept as a label so the
    entry stays readable after the user is deleted. ``detail`` never holds secrets or content."""

    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    actor_label = models.CharField(max_length=150, blank=True)
    action = models.CharField(max_length=64)
    target = models.CharField(max_length=255, blank=True)
    workspace = models.ForeignKey(
        "accounts.Workspace", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    ip = models.GenericIPAddressField(null=True, blank=True)
    detail = models.JSONField(default=dict)

    class Meta:
        verbose_name_plural = "audit entries"

    def __str__(self):
        return f"{self.action} by {self.actor_label or 'nobody'}"


class SchedulerLease(models.Model):
    """A named lease so that only one scheduler process runs at a time."""

    name = models.CharField(max_length=32, primary_key=True)
    holder = models.CharField(max_length=128)
    expires_at = models.DateTimeField()

    def __str__(self):
        return f"{self.name} held by {self.holder}"


class ThrottleCounter(models.Model):
    """How often a caller used one throttled action in one window (see core.throttle)."""

    key = ExactCharField(max_length=128)  # the action's scope and who is counted
    window_start = models.BigIntegerField()  # seconds since the epoch
    count = models.PositiveIntegerField(default=1)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["key", "window_start"], name="throttle_counter_once")
        ]

    def __str__(self):
        return f"{self.key} x{self.count}"


class AlertState(models.Model):
    """Where one administrator alert stands, so it is emailed once, reminded daily and resolved."""

    key = ExactCharField(max_length=128, unique=True)  # for example "source_failing:12"
    raised_at = models.DateTimeField()
    last_sent_at = models.DateTimeField()
    resolved_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return self.key
