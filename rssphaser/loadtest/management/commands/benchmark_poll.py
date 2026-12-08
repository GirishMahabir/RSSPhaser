"""Times polling rounds over every source with a canned HTTP client, against the §5 budget."""

import time

from django.core.management.base import BaseCommand, CommandError

from rssphaser.loadtest import benchmarks
from rssphaser.loadtest.canned_feeds import CannedFeedClient
from rssphaser.sources.scheduler import fetch_workers


class Command(BaseCommand):
    help = "Poll every source twice through the pipeline: a full fetch, then conditional requests."

    def add_arguments(self, parser):
        parser.add_argument(
            "--workers", type=int, default=None, help="fetch threads (default: FETCH_WORKERS)"
        )

    def handle(self, *args, workers, **options):
        workers = workers or fetch_workers()
        client = CannedFeedClient(run_id=str(int(time.time())))
        self.stdout.write(f"{benchmarks.MEASURED_HERE} {benchmarks.NETWORK_NOT_MEASURED}")
        first = benchmarks.poll_round(client, workers)
        if not first.sources:
            raise CommandError("No source has an enabled subscription; run seed_load_test first.")
        self._report("Round 1 (full fetch)", first, workers)
        self._report(
            "Round 2 (conditional requests)", benchmarks.poll_round(client, workers), workers
        )

    def _report(self, name: str, result: benchmarks.RoundResult, workers: int) -> None:
        self.stdout.write(
            f"{name}: {result.sources} sources, {workers} workers, "
            f"outcomes {dict(result.statuses)}; "
            f"{result.not_modified_answers} of {result.sources} answered 304"
        )
        self.stdout.write(benchmarks.poll_verdict(result.seconds))
