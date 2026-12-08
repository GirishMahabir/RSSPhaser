from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from django.test import Client
from prometheus_client import CONTENT_TYPE_LATEST
from prometheus_client.parser import text_string_to_metric_families

from rssphaser.accounts.models import User, Workspace
from rssphaser.articles.models import Article, InboxItem
from rssphaser.core.health import BackupProblem, BackupStatus, instance_health
from rssphaser.core.models import InstanceSettings
from rssphaser.sources.models import Source

TOKEN = "scrape-token-for-tests"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)


def _scrape(client, token=TOKEN):
    return client.get("/metrics", headers={"Authorization": f"Bearer {token}"})


def _samples(response) -> dict[str, float]:
    families = text_string_to_metric_families(response.content.decode())
    return {sample.name: sample.value for family in families for sample in family.samples}


def _source(number, *, failures=0, polled_at=None):
    return Source.objects.create(
        kind="rss",
        config={},
        fetch_key=f"key-{number}",
        display_url="https://example.com/feed",
        consecutive_failures=failures,
        last_polled_at=polled_at,
    )


@pytest.fixture
def metrics_token(settings):
    settings.METRICS_TOKEN = TOKEN


def test_metrics_hidden_without_valid_token(client, db, settings):
    unknown = client.get("/no-such-page")
    assert unknown.status_code == 404

    settings.METRICS_TOKEN = ""
    unset = _scrape(client, token="")
    settings.METRICS_TOKEN = TOKEN
    missing_header = client.get("/metrics")
    wrong_token = _scrape(client, token="not-the-token")
    token_in_query = client.get("/metrics", {"token": TOKEN})
    other_scheme = client.get("/metrics", headers={"Authorization": f"Basic {TOKEN}"})

    for response in (unset, missing_header, wrong_token, token_in_query, other_scheme):
        assert response.status_code == 404
        assert response.content == unknown.content


def test_metrics_values_match_health_report(client, db, metrics_token, monkeypatch):
    instance = InstanceSettings.get()
    instance.scheduler_heartbeat_at = NOW - timedelta(seconds=42)
    instance.save()
    source = _source(1, failures=5, polled_at=NOW - timedelta(minutes=5))
    _source(2, failures=1, polled_at=NOW - timedelta(hours=1))
    _source(3)
    User.objects.create_user(username="reader", password="x")
    User.objects.create_user(username="gone", password="x", is_active=False)
    workspace = Workspace.objects.create(kind="team", name="W", slug="w")
    article = Article.objects.create(source=source, dedup_id="a", title="t", content_hash="h")
    InboxItem.objects.create(workspace=workspace, article=article)
    report = instance_health(now=NOW)
    backup = BackupStatus(True, NOW - timedelta(hours=2), None, "")
    monkeypatch.setattr(
        "rssphaser.core.metrics.instance_health", lambda: replace(report, backup=backup)
    )

    samples = _samples(_scrape(client))

    assert samples == {
        "rssphaser_sources_total": report.sources_total,
        "rssphaser_sources_failing": len(report.failing_sources),
        "rssphaser_scheduler_heartbeat_age_seconds": report.heartbeat_age_seconds,
        "rssphaser_last_poll_age_seconds": 300,
        "rssphaser_backup_last_success_age_seconds": 7200,
        "rssphaser_polling_overdue": 0,
        "rssphaser_backup_failing": 0,
        "rssphaser_inbox_items_total": 1,
        "rssphaser_users_active_total": 1,
    }
    assert samples["rssphaser_sources_total"] == 3
    assert samples["rssphaser_sources_failing"] == 1


def test_metrics_omit_unknown_values(client, db, metrics_token):
    samples = _samples(_scrape(client))

    assert "rssphaser_scheduler_heartbeat_age_seconds" not in samples
    assert "rssphaser_last_poll_age_seconds" not in samples
    assert "rssphaser_backup_last_success_age_seconds" not in samples
    assert "rssphaser_backup_failing" not in samples  # backups are not configured
    assert samples["rssphaser_sources_total"] == 0


def test_metrics_flag_polling_overdue_and_failing_backups(client, db, metrics_token, monkeypatch):
    report = instance_health(now=NOW)
    backup = BackupStatus(True, None, None, "", problem=BackupProblem.NEVER_RAN)
    monkeypatch.setattr(
        "rssphaser.core.metrics.instance_health",
        lambda: replace(report, polling_overdue=True, backup=backup),
    )

    samples = _samples(_scrape(client))

    assert samples["rssphaser_polling_overdue"] == 1
    assert samples["rssphaser_backup_failing"] == 1


def test_metrics_content_type(client, db, metrics_token):
    response = _scrape(client)

    assert response.status_code == 200
    assert response["Content-Type"] == CONTENT_TYPE_LATEST


def test_metrics_answers_head_with_the_token_and_no_body(client, db, metrics_token):
    response = client.head("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})

    assert response.status_code == 200
    assert response["Content-Type"] == CONTENT_TYPE_LATEST
    assert response.content == b""


def test_metrics_scheme_is_case_insensitive(client, db, metrics_token):
    response = client.get("/metrics", headers={"Authorization": f"bearer {TOKEN}"})

    assert response.status_code == 200


@pytest.mark.parametrize("method", ["post", "put"])
def test_metrics_unsafe_methods_without_token_look_like_an_unknown_page(db, metrics_token, method):
    client = Client(enforce_csrf_checks=True)
    unknown = getattr(client, method)("/no-such-page")

    response = getattr(client, method)("/metrics")

    assert response.status_code == unknown.status_code == 404
    assert response.content == unknown.content


def test_metrics_refuses_unsafe_methods_with_the_token(db, metrics_token):
    client = Client(enforce_csrf_checks=True)

    response = client.post("/metrics", headers={"Authorization": f"Bearer {TOKEN}"})

    assert response.status_code == 405
