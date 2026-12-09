from datetime import time

from django.conf import settings
from django.core.validators import MaxLengthValidator, MaxValueValidator, MinValueValidator
from django.db import models

from rssphaser.accounts.models import fold, validate_time_zone
from rssphaser.core.fields import ExactCharField
from rssphaser.core.name_keys import NameKeyMixin


class Contact(models.Model):
    """A person who may receive digests. Belongs to one workspace; never a user account."""

    workspace = models.ForeignKey(
        "accounts.Workspace", on_delete=models.CASCADE, related_name="contacts"
    )
    name = models.CharField(max_length=150)
    email = models.EmailField(max_length=254)
    # Case-folded address: uniqueness never relies on database collation.
    email_key = ExactCharField(max_length=254, editable=False)
    organization = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "email_key"], name="unique_contact_email_per_workspace"
            )
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.email_key = fold(self.email)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "email" in update_fields:
            kwargs["update_fields"] = {*update_fields, "email_key"}
        super().save(*args, **kwargs)


class Digest(NameKeyMixin, models.Model):
    class Schedule(models.TextChoices):
        MANUAL = "manual"
        DAILY = "daily"
        WEEKLY = "weekly"
        MONTHLY = "monthly"

    class Mode(models.TextChoices):
        REVIEW = "review"
        AUTOMATIC = "automatic"

    # The columns the editor sets directly (the rest is relations and state). The form and
    # `services.save_digest` both read this one list, so a new field is one edit here.
    EDITABLE_FIELDS = (
        "name",
        "schedule",
        "send_time",
        "weekday",
        "day_of_month",
        "time_zone",
        "mode",
        "subject",
        "intro",
        "include_summaries",
    )

    workspace = models.ForeignKey(
        "accounts.Workspace", on_delete=models.CASCADE, related_name="digests"
    )
    name = models.CharField(max_length=120)
    name_key = ExactCharField(max_length=120, editable=False)
    collections = models.ManyToManyField("library.Collection", related_name="digests")
    reply_to = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    schedule = models.CharField(max_length=16, choices=Schedule, default=Schedule.WEEKLY)
    send_time = models.TimeField(default=time(8, 0))
    # Monday is 0, as in datetime.weekday().
    weekday = models.PositiveSmallIntegerField(default=0, validators=[MaxValueValidator(6)])
    day_of_month = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(31)]
    )
    time_zone = models.CharField(max_length=64, default="UTC", validators=[validate_time_zone])
    mode = models.CharField(max_length=16, choices=Mode, default=Mode.REVIEW)
    subject = models.CharField(max_length=200)
    intro = models.TextField(blank=True, validators=[MaxLengthValidator(2000)])
    include_summaries = models.BooleanField(default=False)
    enabled = models.BooleanField(default=True)
    disabled_reason = models.CharField(max_length=255, blank=True)
    # The window_end of the last sent or skipped run: the next run starts there.
    cursor = models.DateTimeField(null=True, blank=True)
    next_run_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "name_key"], name="unique_digest_name_per_workspace"
            )
        ]
        indexes = [models.Index(fields=["enabled", "next_run_at"])]

    def __str__(self):
        return self.name


class DigestRecipient(models.Model):
    digest = models.ForeignKey(Digest, on_delete=models.CASCADE, related_name="recipients")
    contact = models.ForeignKey(Contact, on_delete=models.CASCADE, related_name="digest_recipients")
    unsubscribed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["digest", "contact"], name="unique_recipient_per_digest"
            )
        ]

    def __str__(self):
        return f"{self.contact} on {self.digest}"


class DigestRun(models.Model):
    """One edition of a digest: the articles of a window, frozen as items."""

    class Status(models.TextChoices):
        DRAFT = "draft"
        QUEUED = "queued"
        DONE = "done"
        SKIPPED = "skipped"

    # Runs nothing will touch again: the only ones retention may delete.
    FINAL_STATUSES = (Status.DONE, Status.SKIPPED)

    digest = models.ForeignKey(Digest, on_delete=models.CASCADE, related_name="runs")
    status = models.CharField(max_length=16, choices=Status, default=Status.DRAFT)
    # The first run has no lower bound.
    window_start = models.DateTimeField(null=True, blank=True)
    window_end = models.DateTimeField()
    # Copied from the digest at freeze; editable while the run is a draft.
    subject = models.CharField(max_length=200)
    intro = models.TextField(blank=True, validators=[MaxLengthValidator(2000)])
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    reminded_at = models.DateTimeField(null=True, blank=True)
    # Sent with an approval: a repeated request with the same token queues nothing twice.
    request_token = models.UUIDField(null=True, blank=True, unique=True)

    class Meta:
        indexes = [models.Index(fields=["status", "created_at"])]

    def __str__(self):
        return f"{self.digest} until {self.window_end:%Y-%m-%d}"


class DigestRunItem(models.Model):
    """An article as the run froze it. A snapshot, never an Article foreign key, so retention
    can delete the article."""

    run = models.ForeignKey(DigestRun, on_delete=models.CASCADE, related_name="items")
    saved_article = models.ForeignKey(
        "library.SavedArticle", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    collection_name = models.CharField(max_length=120)
    title = models.CharField(max_length=1024)
    link = models.CharField(max_length=2048, blank=True)
    source_label = models.CharField(max_length=255, blank=True)
    published_at = models.DateTimeField(null=True, blank=True)
    client_note = models.TextField(blank=True)
    summary = models.TextField(blank=True)
    position = models.IntegerField(default=0)
    included = models.BooleanField(default=True)

    def __str__(self):
        return self.title


class OutboundEmail(models.Model):
    """One email to one recipient of one run: the outbox row the sender works through."""

    class Status(models.TextChoices):
        PENDING = "pending"
        SENDING = "sending"
        SENT = "sent"
        FAILED = "failed"
        NEEDS_REVIEW = "needs_review"

    # Rows the sender is done with: the only ones retention may delete.
    FINAL_STATUSES = (Status.SENT, Status.FAILED, Status.NEEDS_REVIEW)
    # The error of a row skipped because its recipient unsubscribed: not a delivery problem.
    UNSUBSCRIBED_ERROR = "unsubscribed"
    # The error of a pending row whose recipient was unticked or deleted: it is not sent.
    REMOVED_ERROR = "recipient removed"
    # The error of a row an administrator closed as not sent after reviewing it.
    MARKED_FAILED_ERROR = "marked failed by an administrator"
    # Failures that are no delivery problem: left out of the health counts and the alert.
    NOT_PROBLEMS = (UNSUBSCRIBED_ERROR, REMOVED_ERROR, MARKED_FAILED_ERROR)

    run = models.ForeignKey(DigestRun, on_delete=models.CASCADE, related_name="emails")
    # Unticking a recipient or deleting its contact leaves the row as delivery history (and as
    # part of the day's quota); only the link to the person goes.
    recipient = models.ForeignKey(
        DigestRecipient, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    # The address at queue time, so a later edit of the contact changes nothing in flight.
    email = models.CharField(max_length=254)
    status = models.CharField(max_length=16, choices=Status, default=Status.PENDING)
    attempts = models.PositiveIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    sending_started_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    error = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["run", "recipient"], name="unique_email_per_recipient")
        ]
        indexes = [models.Index(fields=["status", "next_attempt_at"])]

    def __str__(self):
        # No address: this label shows in admin lists and logs.
        return f"Email {self.pk} ({self.status})"
