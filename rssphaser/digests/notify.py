"""Telling a workspace's owners about a digest draft: waiting, forgotten, or held back."""

from datetime import datetime, timedelta

from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from rssphaser.accounts.models import WorkspaceMember
from rssphaser.core import mail
from rssphaser.digests.models import DigestRun

# A draft nobody has reviewed for this long gets one reminder.
REMINDER_AFTER = timedelta(hours=48)

OWNER_ROLES = (WorkspaceMember.Role.OWNER, WorkspaceMember.Role.ADMIN)


def owner_emails(workspace) -> list[str]:
    """Addresses of the active owners and admins; members without an address are left out."""
    members = WorkspaceMember.objects.filter(
        workspace=workspace, role__in=OWNER_ROLES, user__is_active=True
    ).exclude(user__email="")
    return sorted(members.values_list("user__email", flat=True))


def notify_owners(run: DigestRun) -> None:
    """Tell the owners a draft waits for review."""
    count = run.items.filter(included=True).count()
    title = _("Digest draft waiting: %(name)s") % {"name": run.digest.name}
    _mail_owners(run, title, "draft_waiting", {"count": count})


def notify_quota_held(run: DigestRun) -> None:
    """Tell the owners the draft was not sent because the daily limit is reached."""
    title = _("Digest not sent: %(name)s") % {"name": run.digest.name}
    _mail_owners(run, title, "quota_held", {})


def send_reminders(*, now: datetime | None = None) -> int:
    """Remind the owners once of every draft that waited longer than REMINDER_AFTER; returns
    how many drafts were reminded. Drafts of disabled digests and paused workspaces wait."""
    now = now or timezone.now()
    forgotten = DigestRun.objects.filter(
        status=DigestRun.Status.DRAFT,
        reminded_at__isnull=True,
        created_at__lte=now - REMINDER_AFTER,
        digest__enabled=True,
        digest__workspace__digests_paused=False,
    ).select_related("digest__workspace")
    return sum(_remind(run, now) for run in forgotten)


def _remind(run: DigestRun, now: datetime) -> int:
    # The conditional update makes a second scheduler pass skip a run already reminded.
    claimed = DigestRun.objects.filter(pk=run.pk, reminded_at__isnull=True).update(reminded_at=now)
    if not claimed:
        return 0
    title = _("Digest draft still waiting: %(name)s") % {"name": run.digest.name}
    if _mail_owners(run, title, "draft_reminder", {}) == 0:
        # Nobody got it: leave the draft due for the next pass.
        DigestRun.objects.filter(pk=run.pk).update(reminded_at=None)
        return 0
    return 1


def _mail_owners(run: DigestRun, title: str, template: str, extra: dict) -> int:
    """Email each owner; returns how many messages went out."""
    digest = run.digest
    # Task 9 adds the review page (run_review); until then the editor is the closest page.
    path = reverse("digest_edit", args=[digest.workspace.slug, digest.pk])
    context = {"digest": digest, "run": run, "review_url": mail.absolute_url(path), **extra}
    text = render_to_string(f"digests/email/{template}.txt", context)
    addresses = owner_emails(digest.workspace)
    return sum(mail.send(title, text, to=[address]) for address in addresses)
