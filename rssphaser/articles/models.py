from django.db import models
from django.utils import timezone

from rssphaser.core.fields import ExactCharField

EXCERPT_MAX_LENGTH = 4000
# Defined here, with the facts they describe: adapters import it, never the reverse.
SEVERITIES = ("low", "medium", "high", "critical")  # lowest first
SEVERITY_CHOICES = [(severity, severity) for severity in SEVERITIES]


def truncate_excerpt(text: str) -> str:
    """The part of ``text`` a recent item keeps."""
    return text[:EXCERPT_MAX_LENGTH]


class Article(models.Model):
    """One fetched item, stored once per source and shared by every subscribing workspace."""

    source = models.ForeignKey("sources.Source", on_delete=models.CASCADE, related_name="articles")
    # Exact so ids differing only in case stay different items on MariaDB too.
    dedup_id = ExactCharField(max_length=255)
    canonical_url = models.CharField(max_length=2048, blank=True)
    # Hash column because MariaDB cannot index a 2048-character column.
    canonical_url_hash = models.CharField(max_length=64, blank=True, db_index=True)
    identifiers = models.JSONField(default=list)
    title = models.CharField(max_length=1024)
    link = models.CharField(max_length=2048, blank=True)
    html = models.TextField(blank=True)
    text = models.TextField(blank=True)
    author = models.CharField(max_length=255, blank=True)
    published_at = models.DateTimeField(null=True)
    fetched_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(null=True)
    content_hash = models.CharField(max_length=64)
    withdrawn = models.BooleanField(default=False)
    extra = models.JSONField(default=dict)
    # Priority bonus from KEV and severity facts; kept by the poll and the hourly sweep.
    signal_bonus = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["source", "dedup_id"], name="unique_article_per_source")
        ]
        indexes = [models.Index(fields=["published_at"])]

    def __str__(self):
        return self.title


class RecentItem(models.Model):
    """A short-lived unfiltered copy of an item, used to preview what a source publishes."""

    source = models.ForeignKey(
        "sources.Source", on_delete=models.CASCADE, related_name="recent_items"
    )
    dedup_id = ExactCharField(max_length=255)
    title = models.CharField(max_length=1024)
    excerpt = models.TextField(blank=True)
    link = models.CharField(max_length=2048, blank=True)
    published_at = models.DateTimeField(null=True)
    fetched_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source", "dedup_id"], name="unique_recent_item_per_source"
            )
        ]

    def __str__(self):
        return self.title

    def save(self, *args, **kwargs):
        self.excerpt = truncate_excerpt(self.excerpt)
        super().save(*args, **kwargs)


class InboxItem(models.Model):
    """An article that matched a workspace's filters."""

    workspace = models.ForeignKey(
        "accounts.Workspace", on_delete=models.CASCADE, related_name="inbox_items"
    )
    article = models.ForeignKey(Article, on_delete=models.CASCADE, related_name="inbox_items")
    subscription = models.ForeignKey(
        "sources.Subscription", null=True, on_delete=models.SET_NULL, related_name="inbox_items"
    )
    matched_terms = models.JSONField(default=list)
    score = models.IntegerField(default=0)
    matched_at = models.DateTimeField(default=timezone.now)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "article"], name="unique_inbox_item_per_workspace"
            )
        ]
        indexes = [models.Index(fields=["workspace", "-matched_at"])]

    def __str__(self):
        return f"{self.workspace_id}: {self.article_id}"


class InboxMark(models.Model):
    """One member's read and dismissed state for an inbox item."""

    user = models.ForeignKey("accounts.User", on_delete=models.CASCADE, related_name="inbox_marks")
    item = models.ForeignKey(InboxItem, on_delete=models.CASCADE, related_name="marks")
    read_at = models.DateTimeField(null=True)
    dismissed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "item"], name="unique_inbox_mark_per_user")
        ]

    def __str__(self):
        return f"{self.user_id}: {self.item_id}"


class VulnerabilityInfo(models.Model):
    """What the instance knows about one CVE or GHSA id, from the KEV catalog, NVD and GitHub."""

    # A CVE id (upper case) or a GHSA id (lower-case tail), as extract_identifiers writes them.
    identifier = ExactCharField(max_length=64, unique=True)
    kev_added_on = models.DateField(null=True)  # set means "in the KEV catalog"
    kev_ransomware = models.BooleanField(default=False)
    nvd_severity = models.CharField(max_length=8, choices=SEVERITY_CHOICES, blank=True)
    nvd_score = models.DecimalField(max_digits=3, decimal_places=1, null=True)
    github_severity = models.CharField(max_length=8, choices=SEVERITY_CHOICES, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.identifier

    @property
    def in_kev(self) -> bool:
        return self.kev_added_on is not None

    @property
    def severity(self) -> str:
        """NVD scores the CVE itself; GitHub scores one package advisory, so NVD wins."""
        return self.nvd_severity or self.github_severity
