import zoneinfo

from django.contrib.auth.models import AbstractUser, UserManager
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from rssphaser.core.fields import ExactCharField

ROLE_RANK = {"member": 1, "admin": 2, "owner": 3}


def validate_time_zone(value: str) -> None:
    if value not in zoneinfo.available_timezones():
        raise ValidationError(f"{value!r} is not a valid time zone.", code="invalid_time_zone")


def fold(value: str) -> str:
    return value.strip().casefold()


class CaseInsensitiveUserManager(UserManager):
    def get_by_natural_key(self, username):
        return self.get(username_key=fold(username))


class User(AbstractUser):
    objects = CaseInsensitiveUserManager()

    # AbstractUser's definition, on a column the database compares exactly.
    username = ExactCharField(
        _("username"),
        max_length=150,
        unique=True,
        help_text=_("Required. 150 characters or fewer. Letters, digits and @/./+/-/_ only."),
        validators=[AbstractUser.username_validator],
        error_messages={"unique": _("A user with that username already exists.")},
    )
    # Case-folded username: uniqueness never relies on database collation.
    username_key = ExactCharField(max_length=150, unique=True, editable=False)
    display_name = models.CharField(max_length=150, blank=True)
    time_zone = models.CharField(max_length=64, default="UTC", validators=[validate_time_zone])
    # Case-insensitive unique email; NULL (repeatable in a unique column) when the email is blank.
    email_key = ExactCharField(max_length=254, unique=True, null=True, editable=False)  # noqa: DJ001

    def clean(self):
        super().clean()
        errors = {}
        for field, key_field in (("username", "username_key"), ("email", "email_key")):
            if not self._key_fits(field, key_field):
                errors[field] = ValidationError(
                    _("This value is too long once it is normalized."), code="key_too_long"
                )
        if errors:
            raise ValidationError(errors)

    def _key_fits(self, field, key_field):
        # Case folding can lengthen a value ("ß" becomes "ss"), past the key column's size.
        key_length = len(fold(getattr(self, field)))
        return key_length <= self._meta.get_field(key_field).max_length

    def save(self, *args, **kwargs):
        self.username_key = fold(self.username)
        self.email_key = fold(self.email) or None
        update_fields = kwargs.get("update_fields")
        if update_fields is not None:
            extra = {
                k
                for f, k in (("username", "username_key"), ("email", "email_key"))
                if f in update_fields
            }
            kwargs["update_fields"] = {*update_fields, *extra}
        super().save(*args, **kwargs)


class Workspace(models.Model):
    class Kind(models.TextChoices):
        PERSONAL = "personal"
        TEAM = "team"

    kind = models.CharField(max_length=16, choices=Kind)
    name = models.CharField(max_length=150)
    slug = models.SlugField(max_length=64, unique=True)
    personal_owner = models.OneToOneField(
        User,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="personal_workspace",
    )
    general_list = models.OneToOneField(
        "filtering.KeywordList",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(kind="personal", personal_owner__isnull=False)
                | Q(kind="team", personal_owner__isnull=True),
                name="workspace_kind_matches_owner",
            )
        ]

    def __str__(self):
        return self.name


class WorkspaceMember(models.Model):
    class Role(models.TextChoices):
        OWNER = "owner"
        ADMIN = "admin"
        MEMBER = "member"

    workspace = models.ForeignKey(Workspace, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="workspace_memberships")
    role = models.CharField(max_length=16, choices=Role, default=Role.MEMBER)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["workspace", "user"], name="unique_workspace_member")
        ]

    def __str__(self):
        return f"{self.user} in {self.workspace} ({self.role})"
