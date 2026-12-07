from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

from rssphaser.core.fields import ExactCharField
from rssphaser.filtering.engine import normalize


def list_name_key(name: str) -> str:
    """The normalized form that decides whether two list names are the same."""
    return normalize(name.strip())


class KeywordList(models.Model):
    workspace = models.ForeignKey(
        "accounts.Workspace", on_delete=models.CASCADE, related_name="keyword_lists"
    )
    name = models.CharField(max_length=100)
    # Normalized name: uniqueness never relies on database collation. Forms check it themselves
    # because editable=False fields skip form validation.
    name_key = ExactCharField(max_length=100, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["workspace", "name_key"], name="unique_keyword_list_name_per_workspace"
            )
        ]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name_key = list_name_key(self.name)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "name" in update_fields:
            kwargs["update_fields"] = {*update_fields, "name_key"}
        super().save(*args, **kwargs)


class Keyword(models.Model):
    class Mode(models.TextChoices):
        WORD = "word"
        CONTAINS = "contains"

    class Kind(models.TextChoices):
        INCLUDE = "include"
        EXCLUDE = "exclude"

    keyword_list = models.ForeignKey(KeywordList, on_delete=models.CASCADE, related_name="keywords")
    term = models.CharField(max_length=512)
    mode = models.CharField(max_length=16, choices=Mode, default=Mode.WORD)
    kind = models.CharField(max_length=16, choices=Kind, default=Kind.INCLUDE)
    weight = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1), MaxValueValidator(10)]
    )
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.term

    def clean(self):
        if not any(ch.isalnum() for ch in normalize(self.term.strip())):
            raise ValidationError(
                {"term": _("A term needs at least one letter or digit.")}, code="no_alphanumeric"
            )
