from django import forms
from django.utils.translation import gettext_lazy as _

from rssphaser.accounts.models import fold
from rssphaser.digests.models import Contact


class ContactForm(forms.Form):
    """A contact. The address is unique per workspace ignoring case."""

    name = forms.CharField(label=_("Name"), max_length=150)
    email = forms.EmailField(label=_("Email address"), max_length=254)
    organization = forms.CharField(label=_("Organization"), max_length=150, required=False)

    def __init__(self, *args, workspace, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.workspace = workspace
        self.instance = instance
        if instance is not None:
            for field in self.fields:
                self.initial.setdefault(field, getattr(instance, field))

    def clean_email(self):
        email = self.cleaned_data["email"]
        same_address = Contact.objects.filter(workspace=self.workspace, email_key=fold(email))
        if self.instance is not None:
            same_address = same_address.exclude(pk=self.instance.pk)
        if same_address.exists():
            raise forms.ValidationError(
                _("This workspace already has a contact with that address.")
            )
        return email
