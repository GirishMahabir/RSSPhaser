from datetime import UTC, datetime, timedelta

import pytest
from django.contrib.sessions.models import Session

from rssphaser.accounts.models import User
from rssphaser.core.models import InstanceSettings, SchedulerLease
from rssphaser.sources import scheduler
from rssphaser.sources.management.commands import run_scheduler
from rssphaser.sources.models import Source, Subscription
from rssphaser.sources.scheduler import Runner

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


class RecordingExecutor:
    """Stands in for the thread pool: remembers what was submitted, runs nothing."""

    def __init__(self):
        self.submitted = []
        self.is_shut_down = False

    def submit(self, function, *args):
        self.submitted.append((function, args))

    def shutdown(self, wait=True):
        self.is_shut_down = True

    @property
    def source_ids(self):
        return [args[0] for _function, args in self.submitted]


def make_runner(holder="host-a:1"):
    executor = RecordingExecutor()
    return Runner(holder, fetch_workers=2, executor=executor), executor


def make_source(suffix, *, next_poll_at, subscribed=True, enabled=True):
    source = Source.objects.create(
        kind="rss", config={"url": f"https://example.org/{suffix}"}, fetch_key=suffix * 64
    )
    source.next_poll_at = next_poll_at
    source.save(update_fields=["next_poll_at"])
    if subscribed:
        workspace = User.objects.create_user(f"user-{suffix}").personal_workspace
        Subscription.objects.create(workspace=workspace, source=source, enabled=enabled)
    return source


@pytest.fixture(autouse=True)
def _keep_test_connection(monkeypatch):
    monkeypatch.setattr(scheduler, "close_old_connections", lambda: None)


@pytest.mark.django_db
def test_second_runner_does_not_poll_while_lease_held():
    make_source("a", next_poll_at=NOW - timedelta(minutes=1))
    first, first_executor = make_runner("host-a:1")
    second, second_executor = make_runner("host-b:2")

    assert first.tick(NOW) == 1
    assert second.tick(NOW + timedelta(seconds=30)) == 0
    assert second_executor.submitted == []
    assert first_executor.source_ids != []


@pytest.mark.django_db
def test_runner_takes_over_after_expiry():
    source = make_source("a", next_poll_at=NOW - timedelta(minutes=1))
    first, _first_executor = make_runner("host-a:1")
    second, second_executor = make_runner("host-b:2")
    first.tick(NOW)

    later = NOW + timedelta(seconds=scheduler.LEASE_TTL_SECONDS + 1)

    assert second.tick(later) == 1
    assert second_executor.source_ids == [source.id]


@pytest.mark.django_db
def test_in_flight_source_not_submitted_twice():
    make_source("a", next_poll_at=NOW - timedelta(minutes=1))
    runner, executor = make_runner()

    assert runner.tick(NOW) == 1
    assert runner.tick(NOW + timedelta(seconds=30)) == 0
    assert len(executor.submitted) == 1


@pytest.mark.django_db
def test_finished_poll_leaves_flight_and_can_be_submitted_again(monkeypatch):
    source = make_source("a", next_poll_at=NOW - timedelta(minutes=1))
    polled = []
    monkeypatch.setattr(scheduler, "poll_source", polled.append)
    runner, executor = make_runner()
    runner.tick(NOW)

    function, args = executor.submitted[0]
    function(*args)

    assert polled == [source.id]
    assert runner.tick(NOW + timedelta(seconds=30)) == 1


@pytest.mark.django_db
def test_failing_poll_is_logged_and_leaves_flight(monkeypatch, caplog):
    make_source("a", next_poll_at=NOW - timedelta(minutes=1))

    def broken(source_id):
        raise RuntimeError("database unreachable")

    monkeypatch.setattr(scheduler, "poll_source", broken)
    runner, executor = make_runner()
    runner.tick(NOW)

    function, args = executor.submitted[0]
    function(*args)

    assert "database unreachable" in caplog.text
    assert runner.tick(NOW + timedelta(seconds=30)) == 1


@pytest.mark.django_db
def test_only_due_sources_with_subscriptions_are_submitted():
    due = make_source("a", next_poll_at=NOW - timedelta(minutes=1))
    never_polled = make_source("b", next_poll_at=None)
    make_source("c", next_poll_at=NOW + timedelta(minutes=5))
    make_source("d", next_poll_at=NOW - timedelta(minutes=1), subscribed=False)
    make_source("e", next_poll_at=NOW - timedelta(minutes=1), enabled=False)
    runner, executor = make_runner()

    assert runner.tick(NOW) == 2
    assert set(executor.source_ids) == {due.id, never_polled.id}


@pytest.mark.django_db
def test_heartbeat_written():
    runner, _executor = make_runner()

    runner.heartbeat(NOW)

    assert InstanceSettings.get().scheduler_heartbeat_at == NOW


@pytest.mark.django_db
def test_shutdown_releases_lease():
    runner, executor = make_runner("host-a:1")
    other, _other_executor = make_runner("host-b:2")
    runner.tick(NOW)

    runner.shutdown()

    assert executor.is_shut_down
    assert SchedulerLease.objects.get(name="scheduler").expires_at <= datetime.now(UTC)
    assert other.tick(datetime.now(UTC)) == 0  # takes the lease, nothing is due
    assert SchedulerLease.objects.get(name="scheduler").holder == "host-b:2"


@pytest.mark.django_db
def test_retention_job_also_clears_expired_sessions():
    Session.objects.create(
        session_key="expired", session_data="x", expire_date=NOW - timedelta(days=1)
    )
    Session.objects.create(
        session_key="valid", session_data="x", expire_date=datetime.now(UTC) + timedelta(days=1)
    )

    run_scheduler.run_retention()

    assert list(Session.objects.values_list("session_key", flat=True)) == ["valid"]
