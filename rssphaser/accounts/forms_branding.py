from django import forms
from django.utils.translation import gettext_lazy as _

from rssphaser.accounts import branding
from rssphaser.accounts.models import Workspace


class BrandingForm(forms.ModelForm):
    """What a workspace's emails show: name, colour, footer and logo."""

    logo = forms.FileField(
        label=_("Logo"),
        required=False,
        help_text=_("PNG or JPEG, up to 200 KB."),
    )
    remove_logo = forms.BooleanField(label=_("Remove the logo"), required=False)

    class Meta:
        model = Workspace
        fields = ["brand_name", "accent_color", "email_footer"]
        widgets = {"accent_color": forms.TextInput(attrs={"type": "color"})}

    def clean_logo(self):
        upload = self.cleaned_data["logo"]
        if not upload:
            return None
        return branding.read_logo(upload)

    def save(self, commit=True):
        workspace = super().save(commit=commit)
        if self.cleaned_data["remove_logo"]:
            branding.clear_logo(workspace)
        elif self.cleaned_data["logo"]:
            data, content_type = self.cleaned_data["logo"]
            branding.set_logo(workspace, data, content_type)
        return workspace
