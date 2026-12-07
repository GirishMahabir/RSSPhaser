"""Emails to administrators about what needs them: stalled polling, failing sources, backups.

Alerts are derived from the health report (the instance's state now), not from Event rows.
Each alert is emailed when it appears, again as a reminder every 24 hours while it lasts, and
once more when it goes away. AlertState remembers where each one stands between runs.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from smtplib import SMTPException

from django.conf import settings
from django.core.mail import EmailMessage
from django.db.models import Min
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _

from rssphaser.accounts.emails import absolute_url
from rssphaser.accounts.models import User
from rssphaser.core.health import HealthReport, instance_health
from rssphaser.core.models import AlertState, InstanceSettings
from rssphaser.sources.models import Subscription

logger = logging.getLogger(__name__)

REMINDER_INTERVAL = timedelta(hours=24)
BACKUP_MAX_AGE = timedelta(hours=48)
POLLING_STALLED = "polling_stalled"
SOURCE_FAILING_PREFIX = "source_failing:"
BACKUP_FAILED = "backup_failed"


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
    source_id = key.removeprefix(SOURCE_FAILING_PREFIX)
    return _("Source %(id)s keeps failing") % {"id": source_id}


def current_alerts(report: HealthReport, now: datetime) -> list[Alert]:
    """Everything that needs an administrator right now."""
    alerts = []
    alerts += _polling_alerts(report, now)
    alerts += _source_alerts(report)
    alerts += _backup_alerts(report, now)
    return alerts


def _polling_alerts(report: HealthReport, now: datetime) -> list[Alert]:
    if report.scheduler_stale:
        reason = _("The scheduler has not reported in recently.")
    elif _polling_overdue(report, now):
        reason = _("No source has been polled for more than twice the polling interval.")
    else:
        return []
    return [_alert(POLLING_STALLED, reason)]


def _polling_overdue(report: HealthReport, now: datetime) -> bool:
    baseline = _polling_baseline(report)
    if baseline is None:
        return False
    interval = timedelta(minutes=InstanceSettings.get().poll_interval_minutes)
    return now - baseline > 2 * interval


def _polling_baseline(report: HealthReport) -> datetime | None:
    """When polling last made progress; None while there is nothing to poll.

    With no poll ever recorded, the clock starts at the oldest enabled subscription, so a
    broken tick is caught, yet a source added moments ago is not reported as stalled.
    """
    oldest_subscription = Subscription.objects.filter(enabled=True).aggregate(
        oldest=Min("created_at")
    )["oldest"]
    if oldest_subscription is None:
        return None
    return report.last_poll_at or oldest_subscription


def _source_alerts(report: HealthReport) -> list[Alert]:
    return [
        _alert(
            f"{SOURCE_FAILING_PREFIX}{source.id}",
            _("%(url)s has failed %(count)s polls in a row. Last error: %(error)s")
            % {"url": source.masked_url, "count": source.failures, "error": source.last_error},
        )
        for source in report.failing_sources
    ]


def _backup_alerts(report: HealthReport, now: datetime) -> list[Alert]:
    backup = report.backup
    if not backup.configured:
        return []
    if backup.last_failure_at and (
        backup.last_success_at is None or backup.last_failure_at > backup.last_success_at
    ):
        reason = _("The last backup failed: %(reason)s") % {"reason": backup.failure_reason}
    elif backup.last_success_at and now - backup.last_success_at > BACKUP_MAX_AGE:
        reason = _("The last successful backup is more than 48 hours old.")
    else:
        return []
    return [_alert(BACKUP_FAILED, reason)]


def _alert(key: str, body: str) -> Alert:
    return Alert(key=key, subject=alert_title(key), body=body)


def process_alerts(now: datetime | None = None) -> int:
    """Send what is due and record it; returns how many emails were sent."""
    now = now or timezone.now()
    current = {alert.key: alert for alert in current_alerts(instance_health(now), now)}
    delivery = _Delivery.start()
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
    sent = delivery.send("alert_raised", _("Alert"), alert.subject, alert)
    if not sent.done:
        return 0
    AlertState.objects.update_or_create(
        key=alert.key,
        defaults={"raised_at": now, "last_sent_at": now, "resolved_at": None},
    )
    return sent.emails


def _remind(alert: Alert, state: AlertState, delivery: "_Delivery", now: datetime) -> int:
    sent = delivery.send("alert_reminder", _("Reminder"), alert.subject, alert)
    if sent.done:
        state.last_sent_at = now
        state.save(update_fields=["last_sent_at"])
    return sent.emails


def _resolve(state: AlertState, delivery: "_Delivery", now: datetime) -> int:
    sent = delivery.send("alert_resolved", _("Resolved"), alert_title(state.key), None)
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

    def __init__(self, recipients: list[str]):
        self.recipients = recipients

    @classmethod
    def start(cls) -> "_Delivery":
        """Warns once per run when email cannot be sent, so alerts are not flooded later."""
        recipients = list(
            User.objects.filter(is_superuser=True, is_active=True)
            .exclude(email="")
            .order_by("pk")
            .values_list("email", flat=True)
        )
        if not settings.EMAIL_CONFIGURED:
            logger.warning("Alerts are not emailed: email is not configured")
            recipients = []
        elif not recipients:
            logger.warning("Alerts are not emailed: no active superuser has an email address")
        return cls(recipients)

    def send(self, template: str, event: str, title: str, alert: Alert | None) -> _Sent:
        if not self.recipients:
            return _Sent(done=True, emails=0)
        context = {
            "alert": alert,
            "title": title,
            "health_url": absolute_url(reverse("instance_health")),
        }
        message = EmailMessage(
            f"{settings.ACCOUNT_EMAIL_SUBJECT_PREFIX}{event}: {title}",
            render_to_string(f"core/email/{template}.txt", context),
            bcc=self.recipients,  # hidden, so administrators do not see each other's addresses
        )
        try:
            message.send()
        except (OSError, SMTPException) as error:
            logger.warning("Alert email could not be sent; will retry: %s", error)
            return _Sent(done=False, emails=0)
        return _Sent(done=True, emails=1)
