"""Runs the scheduler process: polling, heartbeat, alerts and daily retention. One replica only."""

import logging
import os
import signal
import socket

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.base import SchedulerNotRunningError
from apscheduler.schedulers.blocking import BlockingScheduler
from django.core.management import call_command
from django.core.management.base import BaseCommand

from rssphaser.core import alerts
from rssphaser.core.env import Env
from rssphaser.sources import retention
from rssphaser.sources.scheduler import Runner, with_fresh_connections

logger = logging.getLogger(__name__)

DEFAULT_FETCH_WORKERS = 5
JOB_OPTIONS = {"max_instances": 1, "coalesce": True}


class Command(BaseCommand):
    help = "Poll sources on a schedule while holding the database lease."

    def handle(self, *args, **options):
        holder = f"{socket.gethostname()}:{os.getpid()}"
        fetch_workers = Env().int("FETCH_WORKERS", DEFAULT_FETCH_WORKERS)
        logger.info("Scheduler started; holder=%s, fetch workers=%s", holder, fetch_workers)
        runner = Runner(holder, fetch_workers=fetch_workers)
        scheduler = build_scheduler(runner)
        stop_on_signal(scheduler, runner)
        scheduler.start()


def build_scheduler(runner: Runner) -> BlockingScheduler:
    """The APScheduler with the tick, heartbeat, alerts and retention jobs."""
    scheduler = BlockingScheduler(timezone="UTC", executors={"default": ThreadPoolExecutor(4)})
    scheduler.add_job(
        with_fresh_connections(runner.tick), "interval", seconds=30, id="tick", **JOB_OPTIONS
    )
    scheduler.add_job(
        with_fresh_connections(runner.heartbeat),
        "interval",
        seconds=60,
        id="heartbeat",
        **JOB_OPTIONS,
    )
    scheduler.add_job(
        with_fresh_connections(run_alerts),
        "interval",
        args=[runner],
        minutes=5,
        id="alerts",
        **JOB_OPTIONS,
    )
    scheduler.add_job(
        with_fresh_connections(run_retention),
        "cron",
        args=[runner],
        hour=3,
        minute=15,
        id="retention",
        **JOB_OPTIONS,
    )
    return scheduler


def run_alerts(runner: Runner) -> None:
    """Email administrators about what needs them. Only the lease holder does, so two
    processes never send the same alert twice."""
    if not runner.holds_lease:
        return
    alerts.process_alerts()


def run_retention(runner: Runner) -> None:
    """Delete what is no longer kept, including expired sessions (they live in the database).
    Only the lease holder prunes, so two processes never delete the same rows at once."""
    if not runner.holds_lease:
        return
    retention.prune()
    call_command("clearsessions")


def stop_on_signal(scheduler: BlockingScheduler, runner: Runner) -> None:
    """Make SIGTERM and SIGINT finish running jobs, release the lease and end the process."""
    handle = make_stop_handler(scheduler, runner)
    signal.signal(signal.SIGTERM, handle)
    signal.signal(signal.SIGINT, handle)


def make_stop_handler(scheduler: BlockingScheduler, runner: Runner):
    """A signal handler that stops once; later signals, or one before start(), are harmless."""
    stopping = False

    def handle(signum, _frame):
        nonlocal stopping
        if stopping:
            return
        stopping = True
        logger.info("Received signal %s; shutting down", signum)
        try:
            scheduler.shutdown(wait=True)
        except SchedulerNotRunningError:
            pass
        runner.shutdown()

    return handle
