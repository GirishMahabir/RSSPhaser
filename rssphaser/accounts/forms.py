from allauth.account.models import EmailAddress
from django import forms
from django.contrib.auth.forms import UserChangeForm
from django.core.exceptions import ValidationError

from rssphaser.accounts.models import KEY_FIELDS, User, fold


class KeyUniquenessMixin:
    """Check username and email against the folded key columns.

    The key columns are editable=False, so Django's form validation skips them and a clash
    would surface as an IntegrityError at save time. Compare by key here instead.
    """

    def _clean_unique_by_key(self, field):
        key_field = KEY_FIELDS[field]
        value = self.cleaned_data.get(field)
        if value:
            clash = User.objects.filter(**{key_field: fold(value)})
            if self.instance.pk is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise ValidationError(self.instance.unique_error_message(User, [field]))
        return value

    def clean_username(self):
        # Django's creation form already reports case-insensitive clashes (and returns None).
        parent = getattr(super(), "clean_username", None)
        username = parent() if parent else self.cleaned_data.get("username")
        return self._clean_unique_by_key("username") if username else username

    def clean_email(self):
        email = self._clean_unique_by_key("email")
        if email and self._held_as_address_row(email):
            raise ValidationError(self.instance.unique_error_message(User, ["email"]))
        return email

    def _held_as_address_row(self, email):
        """Whether another user has this address in allauth's table, which also holds the
        addresses a user added or is still confirming and which sign-in resolves."""
        rows = EmailAddress.objects.filter(email__iexact=email)
        if self.instance.pk is not None:
            rows = rows.exclude(user_id=self.instance.pk)
        return rows.exists()


class InviteUserForm(KeyUniquenessMixin, forms.ModelForm):
    """Username and email of a person to invite; the model's clean() checks the key lengths."""

    email = forms.EmailField(max_length=254)

    class Meta:
        model = User
        fields = ("username", "email")


class AdminUserChangeForm(KeyUniquenessMixin, UserChangeForm):
    pass


class ProfileForm(forms.ModelForm):
    """What a user may change about themselves; the model checks the time zone."""

    class Meta:
        model = User
        fields = ("display_name", "time_zone")
