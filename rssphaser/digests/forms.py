from django import forms
from django.utils.translation import gettext_lazy as _

from rssphaser.accounts.models import User, WorkspaceMember, fold, validate_time_zone
from rssphaser.core.name_keys import clean_workspace_name
from rssphaser.digests.models import Contact, Digest
from rssphaser.digests.schedule import weekday_name
from rssphaser.library.models import Collection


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


# The form fields that are plain columns of the digest.
INSTANCE_FIELDS = (
    "name",
    "schedule",
    "send_time",
    "weekday",
    "day_of_month",
    "time_zone",
    "mode",
    "subject",
    "intro",
    "include_summaries",
)


class DigestForm(forms.Form):
    """Everything about a digest except its state. Choices are limited to the workspace's own
    collections and contacts, and its active owners and administrators for the reply-to."""

    name = forms.CharField(label=_("Name"), max_length=120)
    collections = forms.ModelMultipleChoiceField(
        label=_("Collections"),
        queryset=Collection.objects.none(),
        widget=forms.CheckboxSelectMultiple,
    )
    recipients = forms.ModelMultipleChoiceField(
        label=_("Recipients"),
        queryset=Contact.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        required=False,
    )
    schedule = forms.ChoiceField(label=_("Schedule"), choices=Digest.Schedule.choices)
    send_time = forms.TimeField(
        label=_("Send time"), widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M")
    )
    weekday = forms.TypedChoiceField(label=_("Weekday"), coerce=int)
    day_of_month = forms.IntegerField(label=_("Day of the month"), min_value=1, max_value=31)
    time_zone = forms.CharField(
        label=_("Time zone"), max_length=64, validators=[validate_time_zone]
    )
    mode = forms.ChoiceField(label=_("Mode"), choices=Digest.Mode.choices)
    subject = forms.CharField(label=_("Subject"), max_length=200)
    intro = forms.CharField(
        label=_("Introduction"),
        max_length=2000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
    )
    include_summaries = forms.BooleanField(label=_("Include article summaries"), required=False)
    reply_to = forms.ModelChoiceField(
        label=_("Replies go to"), queryset=User.objects.none(), required=False
    )

    def __init__(self, *args, workspace, user, instance=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.workspace = workspace
        self.instance = instance
        self._unsubscribed = self._unsubscribed_contact_ids()
        self._limit_choices()
        self.initial.update(self._initial_values(user, instance))

    def _limit_choices(self) -> None:
        self.fields["collections"].queryset = Collection.objects.filter(
            workspace=self.workspace
        ).order_by("name_key")
        self.fields["recipients"].queryset = Contact.objects.filter(
            workspace=self.workspace
        ).order_by("name", "pk")
        self.fields["reply_to"].queryset = self._reply_to_users()
        self.fields["recipients"].label_from_instance = self._recipient_label
        self.fields["weekday"].choices = [(day, weekday_name(day)) for day in range(7)]

    def _unsubscribed_contact_ids(self) -> set:
        if self.instance is None:
            return set()
        rows = self.instance.recipients.filter(unsubscribed_at__isnull=False)
        return set(rows.values_list("contact_id", flat=True))

    def _recipient_label(self, contact) -> str:
        if contact.pk in self._unsubscribed:
            return _("%(name)s (unsubscribed)") % {"name": contact.name}
        return contact.name

    def _reply_to_users(self):
        managers = WorkspaceMember.objects.filter(
            workspace=self.workspace,
            role__in=[WorkspaceMember.Role.OWNER, WorkspaceMember.Role.ADMIN],
        )
        return User.objects.filter(is_active=True, workspace_memberships__in=managers).order_by(
            "username_key"
        )

    def _initial_values(self, user, instance) -> dict:
        if instance is None:
            return self._new_digest_values(user)
        values = {field: getattr(instance, field) for field in INSTANCE_FIELDS}
        values["reply_to"] = instance.reply_to_id
        values["collections"] = list(instance.collections.values_list("pk", flat=True))
        values["recipients"] = list(instance.recipients.values_list("contact_id", flat=True))
        return values

    def _new_digest_values(self, user) -> dict:
        """The model's defaults, with the creator's time zone and as the reply-to."""
        blank = Digest()
        values = {field: getattr(blank, field) for field in INSTANCE_FIELDS}
        return {**values, "time_zone": user.time_zone, "reply_to": user.pk}

    def clean_name(self):
        return clean_workspace_name(
            Digest,
            self.cleaned_data["name"],
            workspace=self.workspace,
            instance=self.instance,
            taken_message=_("This workspace already has a digest with that name."),
        )


class TokenForm(forms.Form):
    """The one-time token an approve, skip or send-now form carries, so a repeated submit does
    nothing twice."""

    request_token = forms.UUIDField()


class IntroForm(forms.Form):
    intro = forms.CharField(max_length=2000, required=False)
