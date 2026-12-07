from django import forms
from django.utils.translation import gettext_lazy as _

from rssphaser.accounts.models import Workspace


class FeedLinkForm(forms.Form):
    """A new feed link: a label and one of the workspaces the user belongs to."""

    workspace = forms.ModelChoiceField(label=_("Workspace"), queryset=Workspace.objects.none())
    label = forms.CharField(label=_("Label"), max_length=100)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["workspace"].queryset = user_workspaces(user)


def user_workspaces(user):
    """The workspaces `user` belongs to, by name."""
    return Workspace.objects.filter(memberships__user=user).order_by("name")
