from django import forms
from django.utils.translation import gettext_lazy as _

from rssphaser.accounts.models import Workspace
from rssphaser.accounts.services import user_workspaces


class FeedLinkForm(forms.Form):
    """A new feed link: a label and one of the workspaces the user belongs to."""

    workspace = forms.ModelChoiceField(label=_("Workspace"), queryset=Workspace.objects.none())
    label = forms.CharField(label=_("Label"), max_length=100)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["workspace"].queryset = user_workspaces(user)


class CollectionFeedLinkForm(forms.Form):
    """A new feed link to one collection: only a label, the collection is the page's own."""

    label = FeedLinkForm.base_fields["label"]
