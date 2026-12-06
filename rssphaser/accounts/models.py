import zoneinfo

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

ROLE_RANK = {"member": 1, "admin": 2, "owner": 3}


def validate_time_zone(value: str) -> None:
    if value not in zoneinfo.available_timezones():
        raise ValidationError(f"{value!r} is not a valid time zone.", code="invalid_time_zone")


class User(AbstractUser):
    display_name = models.CharField(max_length=150, blank=True)
    time_zone = models.CharField(max_length=64, default="UTC", validators=[validate_time_zone])
    # Case-insensitive unique email; NULL (repeatable in a unique column) when the email is blank.
    email_key = models.CharField(max_length=254, unique=True, null=True, editable=False)  # noqa: DJ001

    def save(self, *args, **kwargs):
        self.email_key = self.email.strip().casefold() or None
        update_fields = kwargs.get("update_fields")
        if update_fields is not None and "email" in update_fields:
            kwargs["update_fields"] = {*update_fields, "email_key"}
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
