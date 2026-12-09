from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from django.contrib.sessions.models import Session

from rssphaser.accounts.models import User
from rssphaser.core.models import InstanceSettings, SchedulerLease
from rssphaser.digests import jobs as mail_jobs
from rssphaser.sources import scheduler
from rssphaser.sources.management.commands import run_scheduler
from rssphaser.sources.models import Source, Subscription
from rssphaser.sources.scheduler import Runner
from rssphaser.sources.services import ensure_instance_wide_sources

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


class RecordingExecutor:
    """Stands in for the thread pool: remembers what was submitted, runs nothing."""

    def __init__(self):
        self.submitted = []
        self.is_shut_down = False

    def submit(self, function, *args):
        if self.is_shut_down:
            raise RuntimeError("cannot schedule new futures after shutdown")
        self.submitted.append((function, args))

    def shutdown(self, wait=True):
        self.is_shut_down = True

    @property
    def source_ids(self):
        return [args[0] for _function, args in self.submitted]


def make_runner(holder="host-a:1"):
    executor = RecordingExecutor()
    return Runner(holder, fetch_workers=2, executor=executor), executor


def make_source(suffix, *, next_poll_at, subscribed=True, enabled=True, kind="rss"):
    source = Source.objects.create(
        kind=kind, config={"url": f"https://example.org/{suffix}"}, fetch_key=suffix * 64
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
    monkeypatch.setattr(scheduler, "close_connections", lambda: None)


@pytest.mark.django_db
def test_second_runner_does_not_poll_while_lease_held():
    make_source("a", next_poll_at=NOW - timedelta(minutes=1))
    first, first_executor = make_runner("host-a:1")
    second, second_executor = make_runner("host-b:2")

    assert first.tick(NOW) == 1
    assert second.tick(NOW + timedelta(seconds=30)) == 0
    assert second_executor.submitted == []
    assert first_executor.source_ids == [Source.objects.get().id]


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
def test_sources_of_a_switched_off_type_are_not_submitted():
    github = make_source("g", next_poll_at=NOW - timedelta(minutes=1), kind="github_advisories")
    uninstalled = make_source("u", next_poll_at=NOW - timedelta(minutes=1), kind="uninstalled")
    runner, executor = make_runner()

    assert runner.tick(NOW) == 1  # the switch is off by default
    assert executor.source_ids == [uninstalled.id]  # polled, so its error is recorded

    InstanceSettings.objects.update(adapter_github_advisories_enabled=True)
    runner.tick(NOW + timedelta(seconds=30))
    assert executor.source_ids == [uninstalled.id, github.id]


def switch_kev_on():
    instance_settings = InstanceSettings.get()  # creates the row on first use
    instance_settings.adapter_cisa_kev_enabled = True
    instance_settings.save()


def kev_sources():
    return Source.objects.filter(kind="cisa_kev")


def make_kev_source_due():
    """Create the KEV source the way a tick does, due before the fixed test clock."""
    ensure_instance_wide_sources()
    kev_sources().update(next_poll_at=NOW - timedelta(minutes=1))
    return kev_sources().get()


@pytest.mark.django_db
def test_kev_source_created_and_polled_without_subscriptions_when_switched_on():
    switch_kev_on()
    make_kev_source_due()
    runner, executor = make_runner()

    assert runner.tick(NOW) == 1
    kev = kev_sources().get()
    assert executor.source_ids == [kev.id]
    assert not kev.subscriptions.exists()
    assert ensure_instance_wide_sources() == 0  # created once, however many ticks
    assert kev_sources().count() == 1


@pytest.mark.django_db
def test_tick_creates_the_kev_source_when_switched_on():
    switch_kev_on()
    runner, _executor = make_runner()

    runner.tick(NOW)

    assert kev_sources().count() == 1


@pytest.mark.django_db
def test_nothing_created_or_polled_while_switched_off():
    runner, executor = make_runner()

    assert runner.tick(NOW) == 0
    assert not kev_sources().exists()
    assert executor.source_ids == []


@pytest.mark.django_db
def test_kev_source_is_kept_but_not_polled_after_the_switch_is_turned_off():
    switch_kev_on()
    make_kev_source_due()
    InstanceSettings.objects.update(adapter_cisa_kev_enabled=False)
    runner, executor = make_runner()

    assert runner.tick(NOW) == 0
    assert executor.source_ids == []
    assert kev_sources().exists()


@pytest.mark.django_db
def test_rss_source_without_subscription_still_not_polled():
    switch_kev_on()
    make_source("r", next_poll_at=NOW - timedelta(minutes=1), subscribed=False)
    kev = make_kev_source_due()
    runner, executor = make_runner()

    assert runner.tick(NOW) == 1
    assert executor.source_ids == [kev.id]


@pytest.mark.django_db
def test_failing_instance_wide_setup_does_not_stop_the_tick(monkeypatch, caplog):
    def broken():
        raise RuntimeError("database unreachable")

    monkeypatch.setattr(scheduler, "ensure_instance_wide_sources", broken)
    due = make_source("a", next_poll_at=NOW - timedelta(minutes=1))
    runner, executor = make_runner()

    assert runner.tick(NOW) == 1
    assert executor.source_ids == [due.id]
    assert "Creating the instance-wide sources failed" in caplog.text


@pytest.mark.django_db
def test_heartbeat_and_retention_run_only_on_the_lease_holder(monkeypatch):
    pruned = []
    monkeypatch.setattr(run_scheduler.retention, "prune", lambda: pruned.append(True))
    holder, _holder_executor = make_runner("host-a:1")
    standby, _standby_executor = make_runner("host-b:2")
    holder.tick(NOW)
    standby.tick(NOW)

    standby.heartbeat(NOW)
    run_scheduler.run_retention(standby)
    assert InstanceSettings.get().scheduler_heartbeat_at is None
    assert pruned == []

    holder.heartbeat(NOW)
    run_scheduler.run_retention(holder)
    assert InstanceSettings.get().scheduler_heartbeat_at == NOW
    assert pruned == [True]


def test_scheduler_registers_the_priority_job():
    job = build_job("priority")

    assert job.trigger.interval == timedelta(seconds=3600)
    assert job.executor == "default"
    assert (job.max_instances, job.coalesce) == (1, True)


@pytest.mark.django_db
def test_priority_sweep_runs_only_on_the_lease_holder(monkeypatch):
    swept = []
    monkeypatch.setattr(run_scheduler.priority, "refresh_bonuses", lambda: swept.append(True))
    holder, _holder_executor = make_runner("host-a:1")
    standby, _standby_executor = make_runner("host-b:2")
    holder.tick(NOW)
    standby.tick(NOW)

    run_scheduler.run_priority(standby)
    assert swept == []

    run_scheduler.run_priority(holder)
    assert swept == [True]


@pytest.mark.django_db
def test_heartbeat_written():
    runner, _executor = make_runner()
    runner.tick(NOW)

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

    runner, _executor = make_runner()
    runner.tick(NOW)

    run_scheduler.run_retention(runner)

    assert list(Session.objects.values_list("session_key", flat=True)) == ["valid"]


@pytest.mark.django_db
def test_runner_that_lost_the_lease_submits_nothing():
    make_source("a", next_poll_at=NOW - timedelta(minutes=1))
    first, first_executor = make_runner("host-a:1")
    second, _second_executor = make_runner("host-b:2")
    first.tick(NOW)
    after_expiry = NOW + timedelta(seconds=scheduler.LEASE_TTL_SECONDS + 1)
    second.tick(after_expiry)
    submitted_before = len(first_executor.submitted)

    assert first.tick(after_expiry + timedelta(seconds=30)) == 0
    assert len(first_executor.submitted) == submitted_before


@pytest.mark.django_db
def test_never_polled_sources_come_first():
    never_polled = make_source("a", next_poll_at=None)
    make_source("b", next_poll_at=NOW - timedelta(minutes=10))
    runner, executor = make_runner()

    runner.tick(NOW)

    assert executor.source_ids[0] == never_polled.id


@pytest.mark.django_db
def test_failed_submit_does_not_leave_source_in_flight():
    make_source("a", next_poll_at=NOW - timedelta(minutes=1))
    runner, executor = make_runner()
    executor.is_shut_down = True

    with pytest.raises(RuntimeError):
        runner.tick(NOW)
    executor.is_shut_down = False

    assert runner.tick(NOW + timedelta(seconds=30)) == 1


def test_wrapped_job_refreshes_connections_before_and_after(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler, "close_old_connections", lambda: calls.append("close"))

    def job():
        calls.append("job")

    scheduler.with_fresh_connections(job)()

    assert calls == ["close", "job", "close"]


def test_wrapped_job_refreshes_connections_even_when_it_fails(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler, "close_old_connections", lambda: calls.append("close"))

    def job():
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        scheduler.with_fresh_connections(job)()

    assert calls == ["close", "close"]


@pytest.mark.django_db
def test_poll_closes_its_connections_afterwards(monkeypatch):
    make_source("a", next_poll_at=NOW - timedelta(minutes=1))
    closed = []
    monkeypatch.setattr(scheduler, "poll_source", lambda source_id: None)
    monkeypatch.setattr(scheduler, "close_connections", lambda: closed.append(True))
    runner, executor = make_runner()
    runner.tick(NOW)

    function, args = executor.submitted[0]
    function(*args)

    assert closed == [True]


@pytest.mark.django_db
def test_stop_handler_is_safe_before_start_and_when_repeated():
    runner, executor = make_runner()
    unstarted = run_scheduler.build_scheduler(runner)
    handle = run_scheduler.make_stop_handler(unstarted, runner)

    handle(15, None)
    handle(2, None)


def test_every_registered_job_refreshes_connections(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler, "close_old_connections", lambda: calls.append("close"))
    monkeypatch.setattr(run_scheduler, "run_retention", lambda runner: calls.append("retention"))
    monkeypatch.setattr(run_scheduler, "run_alerts", lambda runner: calls.append("alerts"))
    monkeypatch.setattr(run_scheduler, "run_priority", lambda runner: calls.append("priority"))
    monkeypatch.setattr(mail_jobs, "run_digests", lambda runner: calls.append("digests"))
    monkeypatch.setattr(mail_jobs, "run_outbox", lambda runner: calls.append("outbox"))
    runner = SimpleNamespace(
        tick=lambda: calls.append("tick"), heartbeat=lambda: calls.append("heartbeat")
    )

    jobs = run_scheduler.build_scheduler(runner).get_jobs()

    assert {job.id for job in jobs} == {
        "tick",
        "heartbeat",
        "alerts",
        "retention",
        "priority",
        "digests",
        "outbox",
    }
    for job in jobs:
        calls.clear()
        job.func(*job.args, **job.kwargs)
        assert calls == ["close", job.id, "close"]


def test_fetch_workers_defaults_and_reads_the_environment(monkeypatch):
    monkeypatch.delenv("FETCH_WORKERS", raising=False)
    assert scheduler.fetch_workers() == scheduler.DEFAULT_FETCH_WORKERS == 5

    monkeypatch.setenv("FETCH_WORKERS", "8")
    assert scheduler.fetch_workers() == 8


def build_job(job_id):
    runner = SimpleNamespace(tick=None, heartbeat=None)
    jobs = run_scheduler.build_scheduler(runner).get_jobs()
    return next(job for job in jobs if job.id == job_id)
