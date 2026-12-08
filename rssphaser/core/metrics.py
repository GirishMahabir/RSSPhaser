"""Prometheus metrics for the instance, read from the database on every scrape.

The values come from ``instance_health()``, the same report the admin health page shows. Only
the inbox and user counts are added here. Nothing is counted in the process: several gunicorn
workers would each report their own numbers.
"""

import secrets
from collections.abc import Iterator
from datetime import datetime

from django.conf import settings
from django.contrib.auth import get_user_model
from django.http import Http404, HttpResponse, HttpResponseNotAllowed
from django.views.decorators.csrf import csrf_exempt
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from prometheus_client.core import GaugeMetricFamily

from rssphaser.articles.models import InboxItem
from rssphaser.core.health import HealthReport, instance_health

BEARER_SCHEME = "bearer"


class InstanceCollector:
    """One gauge per fact. A fact that is unknown (never polled, no heartbeat, backups not
    configured) is left out: a made-up number would hide the problem from an alert rule."""

    def collect(self) -> Iterator[GaugeMetricFamily]:
        report = instance_health()
        yield _gauge("rssphaser_sources_total", "Sources in the instance.", report.sources_total)
        yield _gauge(
            "rssphaser_sources_failing",
            "Sources that failed several polls in a row.",
            len(report.failing_sources),
        )
        yield _gauge(
            "rssphaser_polling_overdue",
            "1 when no source was polled for twice the polling interval, otherwise 0.",
            int(report.polling_overdue),
        )
        yield from _age_gauges(report)
        if report.backup.configured:
            yield _gauge(
                "rssphaser_backup_failing",
                "1 when the last backup failed, is too old or never ran, otherwise 0.",
                int(report.backup.failing),
            )
        yield _gauge(
            "rssphaser_inbox_items_total", "Articles in all inboxes.", InboxItem.objects.count()
        )
        yield _gauge(
            "rssphaser_users_active_total",
            "Active user accounts.",
            get_user_model().objects.filter(is_active=True).count(),
        )


def _age_gauges(report: HealthReport) -> Iterator[GaugeMetricFamily]:
    ages = (
        (
            "rssphaser_scheduler_heartbeat_age_seconds",
            "Seconds since the scheduler last reported in.",
            report.heartbeat_age_seconds,
        ),
        (
            "rssphaser_last_poll_age_seconds",
            "Seconds since any source was last polled.",
            _age_seconds(report.checked_at, report.last_poll_at),
        ),
        (
            "rssphaser_backup_last_success_age_seconds",
            "Seconds since the last successful backup.",
            _age_seconds(report.checked_at, report.backup.last_success_at),
        ),
    )
    for name, documentation, age in ages:
        if age is not None:
            yield _gauge(name, documentation, age)


def _age_seconds(now: datetime, then: datetime | None) -> int | None:
    return None if then is None else int((now - then).total_seconds())


def _gauge(name: str, documentation: str, value: float) -> GaugeMetricFamily:
    family = GaugeMetricFamily(name, documentation)
    family.add_metric([], value)
    return family


def _token_is_valid(request) -> bool:
    expected = settings.METRICS_TOKEN
    scheme, _, given = request.headers.get("Authorization", "").partition(" ")
    if not expected or scheme.lower() != BEARER_SCHEME:
        return False
    return secrets.compare_digest(given.encode(), expected.encode())


# Read-only and authenticated by the token alone (no cookies), so there is no CSRF state to
# protect; with the check on, a POST probe would get a 403 and reveal that the route exists.
@csrf_exempt
def metrics(request):
    # Every refusal, for every method, is the ordinary not-found page, so a probe cannot tell
    # that /metrics exists. Only a caller with the token learns which methods are allowed.
    if not _token_is_valid(request):
        raise Http404
    if request.method not in ("GET", "HEAD"):
        return HttpResponseNotAllowed(["GET", "HEAD"])
    registry = CollectorRegistry()
    registry.register(InstanceCollector())
    return HttpResponse(generate_latest(registry), content_type=CONTENT_TYPE_LATEST)
