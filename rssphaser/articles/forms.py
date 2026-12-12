from django import forms
from django.utils.translation import gettext_lazy as _

from rssphaser.filtering.models import KeywordList
from rssphaser.sources.models import Subscription

DAY_CHOICES = [(1, _("Last day")), (7, _("Last 7 days")), (30, _("Last 30 days"))]
ORDER_NEWEST = "newest"
ORDER_PRIORITY = "priority"
ORDER_CHOICES = [(ORDER_NEWEST, _("Newest first")), (ORDER_PRIORITY, _("Highest priority first"))]


class InboxFilterForm(forms.Form):
    """The inbox's filters. Source and wordlist choices are limited to the workspace, so an id
    from another workspace is an invalid choice and filters nothing."""

    q = forms.CharField(label=_("Search"), required=False)
    source = forms.ModelChoiceField(
        label=_("Source"),
        queryset=Subscription.objects.none(),
        required=False,
        empty_label=_("All sources"),
    )
    list = forms.ModelChoiceField(
        label=_("Wordlist"),
        queryset=KeywordList.objects.none(),
        required=False,
        empty_label=_("All wordlists"),
    )
    days = forms.TypedChoiceField(
        label=_("Date"),
        choices=[("", _("Any time")), *DAY_CHOICES],
        coerce=int,
        empty_value=None,
        required=False,
    )
    order = forms.ChoiceField(
        label=_("Order"), choices=ORDER_CHOICES, initial=ORDER_NEWEST, required=False
    )
    unread = forms.BooleanField(label=_("Unread only"), required=False)
    saved = forms.BooleanField(label=_("Saved only"), required=False)

    def __init__(self, data, *, workspace):
        super().__init__(data)
        self.fields["source"].queryset = Subscription.objects.filter(workspace=workspace).order_by(
            "label"
        )
        self.fields["list"].queryset = KeywordList.objects.filter(workspace=workspace).order_by(
            "name_key"
        )
