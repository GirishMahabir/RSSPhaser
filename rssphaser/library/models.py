from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxLengthValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from rssphaser.core.fields import ExactCharField
from rssphaser.filtering.engine import normalized_key
from rssphaser.sources.content import safe_link

# How long a removed article can be put back before retention deletes the row.
UNDO_WINDOW = timedelta(days=1)


class Collection(models.Model):
    workspace = models.ForeignKey(
        "accounts.Workspace", on_delete=models.CASCADE, related_name="collections"
    )
    name = models.CharField(max_length=120)
    # Normalized name: uniqueness never relies on database collation. Forms check it themselves
    # because editable=False fields skip form validation.
    name_key = ExactCharField(max_length=120, editable=False)
    description = models.TextField(blank=True, validators=[MaxLengthValidator(1000)])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "name_key"], name="unique_collection_name_per_workspace"
            )
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name_key = normalized_key(self.name)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "name" in update_fields:
            kwargs["update_fields"] = {*update_fields, "name_key"}
        super().save(*args, **kwargs)


def validate_collection_name(name: str) -> None:
    """Refuse a name whose normalized key does not fit its column: NFKC can lengthen text."""
    max_length = Collection._meta.get_field("name_key").max_length
    if len(normalized_key(name)) > max_length:
        raise ValidationError(
            _("This name is too long once normalized. Choose a shorter name."),
            code="name_key_too_long",
        )


class CollectionShare(models.Model):
    class Role(models.TextChoices):
        VIEWER = "viewer"
        EDITOR = "editor"

    collection = models.ForeignKey(Collection, on_delete=models.CASCADE, related_name="shares")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="collection_shares"
    )
    role = models.CharField(max_length=16, choices=Role)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["collection", "user"], name="unique_collection_share")
        ]

    def __str__(self):
        return f"{self.user} ({self.role}) on {self.collection}"


class AutoSaveRule(models.Model):
    class MatchIn(models.TextChoices):
        TITLE = "title"
        TITLE_BODY = "title_body"

    workspace = models.ForeignKey(
        "accounts.Workspace", on_delete=models.CASCADE, related_name="auto_save_rules"
    )
    name = models.CharField(max_length=120)
    # Deleting the collection deletes the rules saving into it: a rule without a target could
    # be neither seen nor deleted, yet would still count toward the quota.
    target = models.ForeignKey(Collection, on_delete=models.CASCADE, related_name="auto_save_rules")
    keyword_lists = models.ManyToManyField("filtering.KeywordList", related_name="auto_save_rules")
    # Empty means every source of the workspace.
    subscriptions = models.ManyToManyField(
        "sources.Subscription", blank=True, related_name="auto_save_rules"
    )
    match_in = models.CharField(max_length=16, choices=MatchIn, default=MatchIn.TITLE_BODY)
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class SavedArticle(models.Model):
    class Via(models.TextChoices):
        MANUAL = "manual"
        RULE = "rule"
        LINK = "link"

    collection = models.ForeignKey(
        Collection, on_delete=models.CASCADE, related_name="saved_articles"
    )
    # PROTECT: an article a collection holds must never disappear under it (§3.4).
    article = models.ForeignKey(
        "articles.Article", on_delete=models.PROTECT, related_name="saved_in"
    )
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    added_at = models.DateTimeField(auto_now_add=True)
    via = models.CharField(max_length=16, choices=Via, default=Via.MANUAL)
    rule = models.ForeignKey(
        AutoSaveRule, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    matched_terms = models.JSONField(default=list, blank=True)
    client_note = models.TextField(blank=True, validators=[MaxLengthValidator(2000)])
    # The label the saver saw, so viewers in other workspaces see a name without reading the
    # owner's subscriptions.
    source_label = models.CharField(max_length=255, blank=True)
    position = models.IntegerField(default=0)
    removed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["collection", "article"], name="unique_article_per_collection"
            )
        ]
        indexes = [models.Index(fields=["collection", "position"])]

    def __str__(self):
        return f"{self.article} in {self.collection}"

    @property
    def link(self) -> str:
        """The article's link if it is a safe http(s) one, else an empty string."""
        return safe_link(self.article.link)


class Comment(models.Model):
    """An internal remark on a saved article. Kept apart from SavedArticle so no digest query
    can reach it by accident."""

    saved_article = models.ForeignKey(
        SavedArticle, on_delete=models.CASCADE, related_name="comments"
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    author_label = models.CharField(max_length=150)
    text = models.TextField(validators=[MaxLengthValidator(2000)])
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.author_label}: {self.text[:40]}"
