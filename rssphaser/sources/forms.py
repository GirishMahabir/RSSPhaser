from django import forms
from django.utils.translation import gettext_lazy as _

from rssphaser.filtering.models import KeywordList
from rssphaser.sources.models import Subscription

MAX_OPML_BYTES = 1024 * 1024


class SubscriptionSettingsForm(forms.ModelForm):
    """The switches and the name of one subscription."""

    class Meta:
        model = Subscription
        fields = ["label", "enabled", "use_general_list", "keep_all_items"]


class ListChoiceForm(forms.Form):
    """Picks one wordlist out of ``lists``, which the caller limits to the right ones."""

    keyword_list = forms.ModelChoiceField(queryset=KeywordList.objects.none())

    def __init__(self, *args, lists, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["keyword_list"].queryset = lists


class OpmlUploadForm(forms.Form):
    file = forms.FileField(
        error_messages={"required": _("Choose an OPML file to import.")},
    )

    def clean_file(self):
        uploaded = self.cleaned_data["file"]
        if uploaded.size > MAX_OPML_BYTES:
            raise forms.ValidationError(_("This file is too large. The limit is 1 MB."))
        return uploaded
