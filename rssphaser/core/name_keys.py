"""Names compared by their normalized key, shared by wordlists and collections.

A model with a ``name`` and a ``name_key`` column takes `NameKeyMixin`; its forms call
`clean_workspace_name`, and its services call `validate_name_key_fits`. Uniqueness never relies
on database collation: the key is compared, and a unique constraint on (workspace, name_key)
backs it.
"""

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from rssphaser.filtering.engine import normalized_key


class NameKeyMixin:
    """Keeps ``name_key`` in step with ``name`` on every save."""

    def save(self, *args, **kwargs):
        self.name_key = normalized_key(self.name)
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "name" in update_fields:
            kwargs["update_fields"] = {*update_fields, "name_key"}
        super().save(*args, **kwargs)


def validate_name_key_fits(model, name: str) -> None:
    """Refuse a name whose normalized key does not fit its column: NFKC can lengthen text."""
    max_length = model._meta.get_field("name_key").max_length
    if len(normalized_key(name)) > max_length:
        raise ValidationError(
            _("This name is too long once normalized. Choose a shorter name."),
            code="name_key_too_long",
        )


def clean_workspace_name(model, name: str, *, workspace, instance, taken_message) -> str:
    """The name, if its key fits and no other row of the workspace has the same key.
    Forms check this themselves because editable=False fields skip form validation."""
    validate_name_key_fits(model, name)
    same_name = model.objects.filter(workspace=workspace, name_key=normalized_key(name))
    if instance is not None:
        same_name = same_name.exclude(pk=instance.pk)
    if same_name.exists():
        raise ValidationError(taken_message)
    return name
