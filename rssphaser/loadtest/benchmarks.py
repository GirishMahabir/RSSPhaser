"""Measures the design's budgets (docs/V2_DESIGN.md §5) against seeded load-test data."""

import math
import statistics
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from django.conf import settings
from django.test import Client
from django.urls import reverse

from rssphaser.feeds.services import create_feed_link, revoke
from rssphaser.loadtest.canned_feeds import CannedFeedClient
from rssphaser.loadtest.seeding import load_test_sources, load_test_users
from rssphaser.sources.adapters import switched_off_kinds
from rssphaser.sources.pipeline import poll_source
from rssphaser.sources.scheduler import close_connections

POLL_BUDGET_MINUTES = 15  # §5: a round finishes well inside the 15-minute default interval
POLL_ROUND_BUDGET_SECONDS = POLL_BUDGET_MINUTES * 60
INBOX_BUDGET_SECONDS = 0.5  # §5: the inbox page answers in under 500 ms with 5,000 items
INBOX_REQUESTS = 20  # requests behind the inbox median and 95th percentile
FEED_REVALIDATION_STATUS = 304  # §5: most feed polls answer 304
NOT_MODIFIED = 304

MEASURED_HERE = "Measured on the machine it ran on, not on a reference host."
NETWORK_NOT_MEASURED = "The network is not measured: a canned client answers every request."


@dataclass(frozen=True)
class RoundResult:
    sources: int
    seconds: float
    statuses: Counter
    not_modified_answers: int


def poll_verdict(seconds: float) -> str:
    budget = f"{POLL_BUDGET_MINUTES}-minute budget"
    position = "within" if seconds <= POLL_ROUND_BUDGET_SECONDS else "over"
    return f"poll round {seconds:.1f} s — {position} the {budget}"


def inbox_verdict(p95_seconds: float) -> str:
    position = "within" if p95_seconds < INBOX_BUDGET_SECONDS else "over"
    budget = round(INBOX_BUDGET_SECONDS * 1000)
    return f"inbox p95 {round(p95_seconds * 1000)} ms — {position} the {budget} ms budget"


def percentile(values: list[float], percent: int) -> float:
    """The nearest-rank percentile: the smallest value at or above ``percent`` of the values."""
    ordered = sorted(values)
    rank = math.ceil(percent / 100 * len(ordered))
    return ordered[rank - 1]


def pollable_source_ids() -> list[int]:
    """Every load-test source with an enabled subscription, whatever its ``next_poll_at``.
    Real sources are never listed: the canned client would fail on them and the pipeline would
    record that failure in their health."""
    sources = load_test_sources().filter(subscriptions__enabled=True)
    sources = sources.exclude(kind__in=switched_off_kinds())
    return list(sources.values_list("id", flat=True).distinct())


def poll_round(client: CannedFeedClient, workers: int) -> RoundResult:
    """Poll every pollable source once through the pipeline, as many at a time as the scheduler."""
    source_ids = pollable_source_ids()
    answers_before = client.not_modified_count
    started = time.perf_counter()
    with ThreadPoolExecutor(workers) as pool:
        outcomes = list(pool.map(lambda source_id: _poll(source_id, client), source_ids))
    seconds = time.perf_counter() - started
    return RoundResult(
        sources=len(source_ids),
        seconds=seconds,
        statuses=Counter(outcome.status for outcome in outcomes),
        not_modified_answers=client.not_modified_count - answers_before,
    )


def _poll(source_id: int, client: CannedFeedClient):
    # Like the scheduler's pool threads: do not leave a connection open per thread.
    try:
        return poll_source(source_id, http=client)
    finally:
        close_connections()


@dataclass(frozen=True)
class InboxTiming:
    median: float
    p95: float


def benchmark_user_client() -> tuple[Client, object]:
    """A test client signed in as the first load-test user, and that user."""
    user = load_test_users().order_by("id").first()
    client = Client(SERVER_NAME=settings.PUBLIC_HOST)
    client.force_login(user)
    return client, user


def time_inbox(client: Client, user) -> InboxTiming:
    url = reverse("inbox", kwargs={"slug": user.personal_workspace.slug})
    durations = [_timed_get(client, url) for _ in range(INBOX_REQUESTS)]
    return InboxTiming(statistics.median(durations), percentile(durations, 95))


def _timed_get(client: Client, url: str) -> float:
    started = time.perf_counter()
    response = client.get(url)
    duration = time.perf_counter() - started
    if response.status_code != 200:
        raise RuntimeError(f"{url} answered {response.status_code}, not 200")
    return duration


def feed_statuses(client: Client, user) -> tuple[int, int]:
    """The statuses of the user's feed fetched twice, the second time with the returned
    validator. The link made for the measurement is revoked afterwards."""
    link, token = create_feed_link(user, user.personal_workspace, "load-test benchmark")
    try:
        url = reverse("feed_rss", kwargs={"token": token})
        first = client.get(url)
        second = client.get(url, headers={"If-None-Match": first["ETag"]})
        return first.status_code, second.status_code
    finally:
        revoke(link)
