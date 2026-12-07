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
from django.http import Http404, HttpResponse
from django.views.decorators.http import require_safe
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from prometheus_client.core import GaugeMetricFamily

from rssphaser.articles.models import InboxItem
from rssphaser.core.health import HealthReport, instance_health

BEARER_PREFIX = "Bearer "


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
        yield from _age_gauges(report)
        yield _gauge(
            "rssphaser_inbox_items_total", "Articles in all inboxes.", InboxItem.objects.count()
        )
        yield _gauge(
            "rssphaser_users_active_total",
            "Active user accounts.",
            get_user_model().objects.filter(is_active=True).count(),
        )


def _age_gauges(report: HealthReport) -> Iterator[GaugeMetricFamily]:
    if report.heartbeat_age_seconds is not None:
        yield _gauge(
            "rssphaser_scheduler_heartbeat_age_seconds",
            "Seconds since the scheduler last reported in.",
            report.heartbeat_age_seconds,
        )
    last_poll_age = _age_seconds(report.checked_at, report.last_poll_at)
    if last_poll_age is not None:
        yield _gauge(
            "rssphaser_last_poll_age_seconds",
            "Seconds since any source was last polled.",
            last_poll_age,
        )
    backup_age = _age_seconds(report.checked_at, report.backup.last_success_at)
    if backup_age is not None:
        yield _gauge(
            "rssphaser_backup_last_success_age_seconds",
            "Seconds since the last successful backup.",
            backup_age,
        )


def _age_seconds(now: datetime, then: datetime | None) -> int | None:
    return None if then is None else int((now - then).total_seconds())


def _gauge(name: str, documentation: str, value: float) -> GaugeMetricFamily:
    family = GaugeMetricFamily(name, documentation)
    family.add_metric([], value)
    return family


def _token_is_valid(request) -> bool:
    expected = settings.METRICS_TOKEN
    header = request.headers.get("Authorization", "")
    if not expected or not header.startswith(BEARER_PREFIX):
        return False
    given = header.removeprefix(BEARER_PREFIX)
    return secrets.compare_digest(given.encode(), expected.encode())


@require_safe
def metrics(request):
    # Every refusal is the ordinary not-found page, so a probe cannot tell that /metrics exists.
    if not _token_is_valid(request):
        raise Http404
    registry = CollectorRegistry()
    registry.register(InstanceCollector())
    return HttpResponse(generate_latest(registry), content_type=CONTENT_TYPE_LATEST)
