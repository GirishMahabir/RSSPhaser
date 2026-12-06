import threading
import time

import pytest

import app.scheduler as scheduler_module
from app.scheduler import POLL_JOB_ID, PollScheduler


@pytest.fixture
def poll_scheduler(monkeypatch):
    calls = []
    first_call = threading.Event()

    def fake_cycle(config):
        calls.append(config)
        first_call.set()

    monkeypatch.setattr(scheduler_module, "get_poll_interval", lambda config: 15)
    monkeypatch.setattr(scheduler_module, "run_poll_cycle", fake_cycle)
    ps = PollScheduler(config=object())
    yield ps, calls, first_call
    # APScheduler's memory job store deletes every job on shutdown. Wait until the
    # one-off "initial-poll" job has been processed, so shutdown does not race the
    # scheduler thread removing it (which raises JobLookupError in that thread).
    deadline = time.monotonic() + 5
    while (
        ps.scheduler.running
        and ps.scheduler.get_job("initial-poll") is not None
        and time.monotonic() < deadline
    ):
        time.sleep(0.01)
    ps.shutdown()


def test_poll_job_is_active_after_start(poll_scheduler):
    ps, _, _ = poll_scheduler
    ps.start()
    job = ps.scheduler.get_job(POLL_JOB_ID)
    assert job is not None
    assert job.next_run_time is not None  # None means "added paused" (the bug)


def test_initial_poll_runs_once_at_start(poll_scheduler):
    ps, calls, first_call = poll_scheduler
    ps.start()
    assert first_call.wait(timeout=5)
    time.sleep(0.5)
    assert len(calls) == 1


def test_interval_change_reschedules_active_job(poll_scheduler, monkeypatch):
    ps, _, _ = poll_scheduler
    ps.start()
    monkeypatch.setattr(scheduler_module, "get_poll_interval", lambda config: 5)
    ps._sync_interval()
    job = ps.scheduler.get_job(POLL_JOB_ID)
    assert job.trigger.interval.total_seconds() == 300
    assert job.next_run_time is not None
