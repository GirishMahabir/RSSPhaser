"""Runs the scheduler process: polling, heartbeat and daily retention. One replica only."""

import logging
import os
import signal
import socket

from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.schedulers.blocking import BlockingScheduler
from django.core.management import call_command
from django.core.management.base import BaseCommand

from rssphaser.core.env import Env
from rssphaser.sources import retention
from rssphaser.sources.scheduler import Runner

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
    """The APScheduler with the tick, heartbeat and retention jobs."""
    scheduler = BlockingScheduler(timezone="UTC", executors={"default": ThreadPoolExecutor(4)})
    scheduler.add_job(runner.tick, "interval", seconds=30, id="tick", **JOB_OPTIONS)
    scheduler.add_job(runner.heartbeat, "interval", seconds=60, id="heartbeat", **JOB_OPTIONS)
    scheduler.add_job(run_retention, "cron", hour=3, minute=15, id="retention", **JOB_OPTIONS)
    return scheduler


def run_retention() -> None:
    """Delete what is no longer kept, including expired sessions (they live in the database)."""
    retention.prune()
    call_command("clearsessions")


def stop_on_signal(scheduler: BlockingScheduler, runner: Runner) -> None:
    """Make SIGTERM and SIGINT finish running jobs, release the lease and end the process."""

    def handle(signum, _frame):
        logger.info("Received signal %s; shutting down", signum)
        scheduler.shutdown(wait=True)
        runner.shutdown()

    signal.signal(signal.SIGTERM, handle)
    signal.signal(signal.SIGINT, handle)
