"""Times the inbox page and the feed's 304 revalidation against the §5 budgets."""

from django.core.management.base import BaseCommand, CommandError

from rssphaser.loadtest import benchmarks
from rssphaser.loadtest.seeding import load_test_users

STATIC_FILES_NOTE = (
    "Static files must be collected first (collectstatic), as in the deployed image."
)


class Command(BaseCommand):
    help = (
        "Measure the inbox page and the feed as a load-test user. "
        "Run collectstatic first, as in the deployed image: pages need the static manifest."
    )

    def handle(self, *args, **options):
        if not load_test_users().exists():
            raise CommandError("No load-test user; run seed_load_test first.")
        client, user = benchmarks.benchmark_user_client()
        self.stdout.write(benchmarks.MEASURED_HERE)
        self.stdout.write(STATIC_FILES_NOTE)
        self._report_inbox(benchmarks.time_inbox(client, user))
        self._report_feed(*benchmarks.feed_statuses(client, user))

    def _report_inbox(self, timing: benchmarks.InboxTiming) -> None:
        self.stdout.write(
            f"inbox median {round(timing.median * 1000)} ms over "
            f"{benchmarks.INBOX_REQUESTS} requests"
        )
        self.stdout.write(benchmarks.inbox_verdict(timing.p95))

    def _report_feed(self, first: int, second: int) -> None:
        self.stdout.write(f"feed first request: {first}")
        self.stdout.write(f"feed second request: {second}")
        revalidated = second == benchmarks.FEED_REVALIDATION_STATUS
        verdict = "as the budget expects" if revalidated else "not the 304 the budget expects"
        self.stdout.write(f"feed revalidation — {verdict}")
