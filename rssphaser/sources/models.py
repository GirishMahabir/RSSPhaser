from django.db import models


class Source(models.Model):
    """One remote feed, fetched once however many workspaces subscribe to it."""

    class Status(models.TextChoices):
        NEVER = "never"
        OK = "ok"
        NOT_MODIFIED = "not_modified"
        ERROR = "error"

    kind = models.CharField(max_length=32)
    config = models.JSONField()
    fetch_key = models.CharField(max_length=64, unique=True)
    # Safe to show: no credentials and no query string (see the adapter's display_url).
    display_url = models.CharField(max_length=2048, blank=True)
    etag = models.CharField(max_length=512, blank=True)
    last_modified = models.CharField(max_length=255, blank=True)
    cursor = models.JSONField(default=dict)
    interval_minutes = models.PositiveIntegerField(
        null=True, blank=True, help_text="Empty means the instance default."
    )
    next_poll_at = models.DateTimeField(null=True, db_index=True)
    consecutive_failures = models.PositiveIntegerField(default=0)
    last_polled_at = models.DateTimeField(null=True)
    last_status = models.CharField(max_length=16, choices=Status, default=Status.NEVER)
    last_error = models.TextField(blank=True)
    last_duration_ms = models.PositiveIntegerField(null=True)
    last_new_items = models.PositiveIntegerField(default=0)
    skipped_by_flood_guard = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.kind}: {self.display_url}"


class Subscription(models.Model):
    """A workspace's view of a source: its own label, switches and wordlists."""

    workspace = models.ForeignKey(
        "accounts.Workspace", on_delete=models.CASCADE, related_name="subscriptions"
    )
    source = models.ForeignKey(Source, on_delete=models.CASCADE, related_name="subscriptions")
    label = models.CharField(max_length=255)
    enabled = models.BooleanField(default=True)
    use_general_list = models.BooleanField(default=True)
    keep_all_items = models.BooleanField(default=False)
    keyword_lists = models.ManyToManyField(
        "filtering.KeywordList", blank=True, related_name="subscriptions"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # Empty until the first successful poll after subscribing, which also files the matching
    # items the source already had (the backfill).
    backfilled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "source"], name="unique_subscription_per_workspace"
            )
        ]

    def __str__(self):
        return self.label
