"""Emails to administrators about what needs them: stalled polling, failing sources, backups.

Alerts are derived from the health report (the instance's state now), not from Event rows.
Each alert is emailed when it appears, again as a reminder every 24 hours while it lasts, and
once more when it goes away. AlertState remembers where each one stands between runs.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from rssphaser.accounts.models import User
from rssphaser.core import mail
from rssphaser.core.health import (
    BackupProblem,
    HealthReport,
    backup_too_old_reason,
    instance_health,
    polling_overdue_reason,
)
from rssphaser.core.models import AlertState

logger = logging.getLogger(__name__)

REMINDER_INTERVAL = timedelta(hours=24)
POLLING_STALLED = "polling_stalled"
SOURCE_FAILING_PREFIX = "source_failing:"
BACKUP_FAILED = "backup_failed"
EMAILS_NEED_REVIEW = "emails_need_review"
EMAILS_FAILING = "emails_failing"


@dataclass(frozen=True)
class Alert:
    key: str
    subject: str  # a short title; the email adds the event ("Reminder", "Resolved")
    body: str


def alert_title(key: str) -> str:
    """The short title for an alert key; also what the "resolved" email names."""
    if key == POLLING_STALLED:
        return _("Polling has stalled")
    if key == BACKUP_FAILED:
        return _("Backups are failing")
    if key == EMAILS_NEED_REVIEW:
        return _("Digest emails need review")
    if key == EMAILS_FAILING:
        return _("Digest emails are failing")
    source_id = key.removeprefix(SOURCE_FAILING_PREFIX)
    return _("Source %(id)s keeps failing") % {"id": source_id}


def current_alerts(report: HealthReport) -> list[Alert]:
    """Everything that needs an administrator right now: the report's flags, as alerts."""
    alerts = []
    alerts += _polling_alerts(report)
    alerts += _source_alerts(report)
    alerts += _backup_alerts(report)
    alerts += _email_alerts(report)
    return alerts


def _polling_alerts(report: HealthReport) -> list[Alert]:
    if report.scheduler_stale:
        reason = _("The scheduler has not reported in recently.")
    elif report.polling_overdue:
        reason = polling_overdue_reason()
    else:
        return []
    return [_alert(POLLING_STALLED, reason)]


def _source_alerts(report: HealthReport) -> list[Alert]:
    return [
        _alert(
            f"{SOURCE_FAILING_PREFIX}{source.id}",
            _("%(url)s has failed %(count)s polls in a row. Last error: %(error)s")
            % {"url": source.masked_url, "count": source.failures, "error": source.last_error},
        )
        for source in report.failing_sources
    ]


def _backup_alerts(report: HealthReport) -> list[Alert]:
    backup = report.backup
    if backup.problem == BackupProblem.FAILED:
        reason = _("The last backup failed: %(reason)s") % {"reason": backup.failure_reason}
    elif backup.problem == BackupProblem.TOO_OLD:
        reason = backup_too_old_reason()
    elif backup.problem == BackupProblem.NEVER_RAN:
        reason = _("Backups are set up, but no backup has completed yet.")
    else:
        return []
    return [_alert(BACKUP_FAILED, reason)]


def _email_alerts(report: HealthReport) -> list[Alert]:
    alerts = []
    count = report.emails_needs_review
    if count:
        reason = ngettext(
            "%(count)s digest email was held because it may or may not have been sent.",
            "%(count)s digest emails were held because they may or may not have been sent.",
            count,
        )
        alerts.append(_alert(EMAILS_NEED_REVIEW, reason % {"count": count}))
    count = report.emails_failed_recent
    if count:
        reason = ngettext(
            "%(count)s digest email failed in the last 24 hours.",
            "%(count)s digest emails failed in the last 24 hours.",
            count,
        )
        alerts.append(_alert(EMAILS_FAILING, reason % {"count": count}))
    return alerts


def _alert(key: str, body: str) -> Alert:
    return Alert(key=key, subject=alert_title(key), body=body)


def process_alerts(now: datetime | None = None) -> int:
    """Send what is due and record it; returns how many emails were sent."""
    now = now or timezone.now()
    report = instance_health(now)
    current = {alert.key: alert for alert in current_alerts(report)}
    delivery = _Delivery()
    sent = 0
    for alert in current.values():
        sent += _raise_or_remind(alert, delivery, now)
    for state in AlertState.objects.filter(resolved_at__isnull=True).exclude(key__in=current):
        sent += _resolve(state, delivery, now)
    return sent


def _raise_or_remind(alert: Alert, delivery: "_Delivery", now: datetime) -> int:
    state = AlertState.objects.filter(key=alert.key).first()
    if state is None or state.resolved_at is not None:
        return _raise(alert, delivery, now)
    if now - state.last_sent_at >= REMINDER_INTERVAL:
        return _remind(alert, state, delivery, now)
    return 0


def _raise(alert: Alert, delivery: "_Delivery", now: datetime) -> int:
    """A new alert, or one that went away and came back (which starts over)."""
    sent = delivery.send("alert_raised", _("Alert"), alert)
    if not sent.done:
        return 0
    AlertState.objects.update_or_create(
        key=alert.key,
        defaults={"raised_at": now, "last_sent_at": now, "resolved_at": None},
    )
    return sent.emails


def _remind(alert: Alert, state: AlertState, delivery: "_Delivery", now: datetime) -> int:
    sent = delivery.send("alert_reminder", _("Reminder"), alert)
    if sent.done:
        state.last_sent_at = now
        state.save(update_fields=["last_sent_at"])
    return sent.emails


def _resolve(state: AlertState, delivery: "_Delivery", now: datetime) -> int:
    # Nothing is wrong any more, so there is no body: the email names what was resolved.
    gone = Alert(key=state.key, subject=alert_title(state.key), body="")
    sent = delivery.send("alert_resolved", _("Resolved"), gone)
    if sent.done:
        state.resolved_at = now
        state.save(update_fields=["resolved_at"])
    return sent.emails


@dataclass(frozen=True)
class _Sent:
    done: bool  # the alert's state may move on (it was emailed, or nobody can be emailed)
    emails: int


class _Delivery:
    """Emails to the administrators, or the reason there is nobody to email."""

    def __init__(self):
        self.recipients, self.no_recipients_reason = _recipients()
        self.warned = False

    def send(self, template: str, event: str, alert: Alert) -> _Sent:
        if not self.recipients:
            self._warn_once()
            return _Sent(done=True, emails=0)
        context = {"alert": alert, "health_url": mail.absolute_url(reverse("instance_health"))}
        sent = mail.send(
            f"{event}: {alert.subject}",
            render_to_string(f"core/email/{template}.txt", context),
            bcc=self.recipients,  # hidden, so administrators do not see each other's addresses
        )
        return _Sent(done=sent, emails=int(sent))

    def _warn_once(self) -> None:
        """Said when an alert is due and cannot be emailed: once per run, never when idle."""
        if not self.warned:
            logger.warning("Alerts are not emailed: %s", self.no_recipients_reason)
            self.warned = True


def _recipients() -> tuple[list[str], str]:
    """The administrators' addresses, or no addresses and the reason why."""
    if not settings.EMAIL_CONFIGURED:
        return [], "email is not configured"
    addresses = list(
        User.objects.filter(is_superuser=True, is_active=True)
        .exclude(email="")
        .order_by("pk")
        .values_list("email", flat=True)
    )
    if not addresses:
        return [], "no active superuser has an email address"
    return addresses, ""
