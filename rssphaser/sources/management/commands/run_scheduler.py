"""Runs the scheduler process: polling, heartbeat, alerts, retention and priority sweeps.

One replica only.
"""

import logging
import os
import signal
import socket

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.base import SchedulerNotRunningError
from apscheduler.schedulers.blocking import BlockingScheduler
from django.core.management import call_command
from django.core.management.base import BaseCommand

from rssphaser.articles import priority
from rssphaser.core import alerts
from rssphaser.digests import jobs as mail_jobs
from rssphaser.sources import retention
from rssphaser.sources.scheduler import Runner, fetch_workers, with_fresh_connections

logger = logging.getLogger(__name__)

JOB_OPTIONS = {"max_instances": 1, "coalesce": True}


class Command(BaseCommand):
    help = "Poll sources on a schedule while holding the database lease."

    def handle(self, *args, **options):
        holder = f"{socket.gethostname()}:{os.getpid()}"
        workers = fetch_workers()
        logger.info("Scheduler started; holder=%s, fetch workers=%s", holder, workers)
        runner = Runner(holder, fetch_workers=workers)
        scheduler = build_scheduler(runner)
        stop_on_signal(scheduler, runner)
        scheduler.start()


def build_scheduler(runner: Runner) -> BlockingScheduler:
    """The APScheduler with the tick, heartbeat, alerts, retention and mail jobs."""
    # Mail has its own pool, so a slow poll can never delay a digest.
    scheduler = BlockingScheduler(
        timezone="UTC",
        executors={"default": ThreadPoolExecutor(4), "mail": ThreadPoolExecutor(2)},
    )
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
    scheduler.add_job(
        with_fresh_connections(run_priority),
        "interval",
        args=[runner],
        seconds=3600,
        id="priority",
        **JOB_OPTIONS,
    )
    _add_mail_jobs(scheduler, runner)
    return scheduler


def _add_mail_jobs(scheduler: BlockingScheduler, runner: Runner) -> None:
    mail = {"executor": "mail", "args": [runner], **JOB_OPTIONS}
    scheduler.add_job(
        with_fresh_connections(mail_jobs.run_digests),
        "interval",
        seconds=60,
        id="digests",
        **mail,
    )
    scheduler.add_job(
        with_fresh_connections(mail_jobs.run_outbox),
        "interval",
        seconds=30,
        id="outbox",
        **mail,
    )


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


def run_priority(runner: Runner) -> None:
    """Refresh the priority bonus of recent articles, as KEV and severity facts change after
    an article is stored. Only the lease holder sweeps."""
    if not runner.holds_lease:
        return
    priority.refresh_bonuses()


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
