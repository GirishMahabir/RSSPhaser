from io import StringIO

import pytest
from django.core.management import call_command

from rssphaser.accounts.models import User
from rssphaser.feeds.models import FeedLink
from rssphaser.loadtest import benchmarks
from rssphaser.sources.models import Source

SEED = ("--users", "2", "--sources", "5", "--items-per-workspace", "30")


def run(command, *args):
    out = StringIO()
    call_command(command, *args, stdout=out)
    return out.getvalue()


@pytest.fixture
def seeded(db):
    run("seed_load_test", *SEED)


# Polling runs in worker threads, which see only committed rows. One worker: SQLite's in-memory
# test database locks under concurrent writers; the production concurrency is measured by hand.
@pytest.mark.django_db(transaction=True)
def test_benchmark_poll_reports_budget_verdict(seeded):
    output = run("benchmark_poll", "--workers", "1")

    assert "within the 15-minute budget" in output
    assert "network is not measured" in output
    assert "Measured on the machine it ran on" in output
    assert "5 of 5 answered 304" in output
    assert Source.objects.filter(last_status="not_modified").count() == 5


def test_poll_verdict_names_an_overrun():
    assert benchmarks.poll_verdict(16 * 60) == "poll round 960.0 s — over the 15-minute budget"
    assert benchmarks.poll_verdict(12.3) == "poll round 12.3 s — within the 15-minute budget"


def test_benchmark_pages_measures_inbox_and_feed_304(seeded):
    output = run("benchmark_pages")

    assert "inbox median" in output
    assert "inbox p95" in output
    assert "within the 500 ms budget" in output
    assert "feed first request: 200" in output
    assert "feed second request: 304" in output
    assert "Measured on the machine it ran on" in output
    assert not FeedLink.objects.filter(revoked_at__isnull=True).exists()
    assert User.objects.filter(username="loadtest-1").exists()


def test_inbox_verdict_names_an_overrun():
    line = benchmarks.inbox_verdict(0.612)

    assert line == "inbox p95 612 ms — over the 500 ms budget"


def test_inbox_verdict_within_budget():
    assert benchmarks.inbox_verdict(0.312) == "inbox p95 312 ms — within the 500 ms budget"


def test_percentile_uses_the_nearest_rank():
    values = [float(n) for n in range(1, 21)]

    assert benchmarks.percentile(values, 95) == 19.0
    assert benchmarks.percentile(values, 50) == 10.0
