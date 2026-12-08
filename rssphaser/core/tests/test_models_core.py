from datetime import UTC, datetime, timedelta

import pytest

from rssphaser.core.models import Event, InstanceSettings, SchedulerLease
from rssphaser.core.services import acquire_lease, record_event, release_lease

pytestmark = pytest.mark.django_db

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def test_get_creates_defaults():
    s = InstanceSettings.get()
    assert s.pk == 1
    assert s.poll_interval_minutes == 15
    assert s.retention_inbox_days == 90
    assert s.retention_inbox_max_items == 5000
    assert s.recent_item_days == 7
    assert s.flood_guard_per_poll == 200
    assert s.legacy_feed_user is None
    assert s.adapter_rss_enabled is True
    assert s.adapter_github_advisories_enabled is False
    assert s.scheduler_heartbeat_at is None
    assert InstanceSettings.get().pk == 1


def test_save_keeps_single_row():
    InstanceSettings.get()
    InstanceSettings(poll_interval_minutes=30).save()
    assert InstanceSettings.objects.count() == 1
    assert InstanceSettings.objects.get().poll_interval_minutes == 30


def test_first_holder_acquires():
    assert acquire_lease("scheduler", "a", 90, now=NOW) is True
    lease = SchedulerLease.objects.get(name="scheduler")
    assert lease.holder == "a"
    assert lease.expires_at == NOW + timedelta(seconds=90)


def test_other_holder_denied_while_valid():
    acquire_lease("scheduler", "a", 90, now=NOW)
    assert acquire_lease("scheduler", "b", 90, now=NOW + timedelta(seconds=30)) is False
    assert SchedulerLease.objects.get(name="scheduler").holder == "a"


def test_same_holder_renews():
    acquire_lease("scheduler", "a", 90, now=NOW)
    later = NOW + timedelta(seconds=60)
    assert acquire_lease("scheduler", "a", 90, now=later) is True
    assert SchedulerLease.objects.get(name="scheduler").expires_at == later + timedelta(seconds=90)


def test_takeover_after_expiry():
    acquire_lease("scheduler", "a", 90, now=NOW)
    assert acquire_lease("scheduler", "b", 90, now=NOW + timedelta(seconds=90)) is True
    assert SchedulerLease.objects.get(name="scheduler").holder == "b"


def test_release_lets_another_holder_acquire():
    acquire_lease("scheduler", "a", 90, now=NOW)
    release_lease("scheduler", "b", now=NOW)  # not the holder: no effect
    assert acquire_lease("scheduler", "b", 90, now=NOW) is False
    release_lease("scheduler", "a", now=NOW)
    assert acquire_lease("scheduler", "b", 90, now=NOW) is True


def test_record_event_stores_payload():
    event = record_event("article.matched", payload={"n": 1})
    event.refresh_from_db()
    assert isinstance(event, Event)
    assert event.kind == "article.matched"
    assert event.payload == {"n": 1}
    assert event.workspace is None
    assert event.processed_at is None
    assert record_event("x").payload == {}


@pytest.mark.parametrize(
    ("collections", "digests", "expected"),
    [(True, True, True), (True, False, False), (False, True, False), (False, False, False)],
)
def test_digests_are_on_only_when_collections_are_on_too(collections, digests, expected):
    settings = InstanceSettings(collections_enabled=collections, digests_enabled=digests)
    assert settings.digests_on is expected
