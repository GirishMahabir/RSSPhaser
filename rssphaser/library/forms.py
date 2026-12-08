from django import forms
from django.utils.translation import gettext_lazy as _

from rssphaser.filtering.engine import normalized_key
from rssphaser.library.models import Collection, validate_collection_name


class CollectionForm(forms.Form):
    """Name and description of a collection; names are unique per workspace ignoring case and
    width."""

    name = forms.CharField(label=_("Name"), max_length=120)
    description = forms.CharField(
        label=_("Description"),
        max_length=1000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
    )

    def __init__(self, *args, workspace, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.workspace = workspace
        self.instance = instance
        if instance is not None:
            self.initial.setdefault("name", instance.name)
            self.initial.setdefault("description", instance.description)

    def clean_name(self):
        name = self.cleaned_data["name"]
        validate_collection_name(name)
        same_name = Collection.objects.filter(
            workspace=self.workspace, name_key=normalized_key(name)
        )
        if self.instance is not None:
            same_name = same_name.exclude(pk=self.instance.pk)
        if same_name.exists():
            raise forms.ValidationError(
                _("This workspace already has a collection with that name.")
            )
        return name


class NoteForm(forms.Form):
    """The client note of an item; empty clears it."""

    client_note = forms.CharField(max_length=2000, required=False)


class AddLinkForm(forms.Form):
    """The address of a web page to add to a collection, with an optional client note."""

    url = forms.CharField(
        label=_("Add an article by link"),
        max_length=2048,
        widget=forms.URLInput(attrs={"placeholder": "https://example.org/advisory/2026-0042"}),
    )
    client_note = forms.CharField(
        label=_("Client note (optional)"), max_length=2000, required=False
    )


class CommentForm(forms.Form):
    text = forms.CharField(max_length=2000)


class MoveForm(forms.Form):
    """The collection to move an item to; only `targets` are valid choices."""

    target = forms.ModelChoiceField(queryset=Collection.objects.none())

    def __init__(self, *args, targets, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["target"].queryset = targets
