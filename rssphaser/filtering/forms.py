from django import forms
from django.utils.translation import gettext_lazy as _

from rssphaser.filtering.engine import normalized_key
from rssphaser.filtering.models import Keyword, KeywordList, validate_list_name
from rssphaser.filtering.services import is_general_list

MAX_BULK_LINES = 500


class WordlistForm(forms.Form):
    """Name of a wordlist; names are unique per workspace ignoring case and width."""

    name = forms.CharField(label=_("Name"), max_length=100)

    def __init__(self, *args, workspace, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.workspace = workspace
        self.instance = instance
        if instance is not None:
            self.initial.setdefault("name", instance.name)

    def clean(self):
        if self.instance is not None and is_general_list(self.instance):
            raise forms.ValidationError(_("The general list cannot be renamed."))
        return super().clean()

    def clean_name(self):
        name = self.cleaned_data["name"]
        validate_list_name(name)
        same_name = KeywordList.objects.filter(
            workspace=self.workspace, name_key=normalized_key(name)
        )
        if self.instance is not None:
            same_name = same_name.exclude(pk=self.instance.pk)
        if same_name.exists():
            raise forms.ValidationError(_("This workspace already has a wordlist with that name."))
        return name


class KeywordForm(forms.ModelForm):
    """One term; the model's own rules decide what is valid."""

    class Meta:
        model = Keyword
        fields = ["term", "mode", "kind", "weight"]


class BulkTermsForm(forms.Form):
    lines = forms.CharField(widget=forms.Textarea)
    mode = forms.ChoiceField(choices=Keyword.Mode.choices)
    kind = forms.ChoiceField(choices=Keyword.Kind.choices)

    def clean_lines(self):
        lines = self.cleaned_data["lines"]
        if len(lines.splitlines()) > MAX_BULK_LINES:
            raise forms.ValidationError(
                _("Paste at most %(count)d lines at a time."), params={"count": MAX_BULK_LINES}
            )
        return lines
