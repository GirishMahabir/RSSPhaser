"""Seeds the data the load test needs, and removes exactly that data again.

The shape follows the design's sizing (docs/V2_DESIGN.md §5): every user subscribes to up to
200 of the shared sources, has a general list of 20 terms, and has an inbox full of items.
Everything the seed creates can be told apart: users are named ``loadtest-<n>``, and sources
have a host under ``SOURCE_HOST_SUFFIX`` (an example domain, never contacted).
"""

from dataclasses import dataclass
from datetime import timedelta

from django.contrib.auth.hashers import UNUSABLE_PASSWORD_PREFIX
from django.db import transaction
from django.utils import timezone

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article, InboxItem
from rssphaser.core.hashing import sha256_hex
from rssphaser.filtering.models import Keyword
from rssphaser.filtering.services import add_keyword, ensure_general_list
from rssphaser.sources.models import Source, Subscription
from rssphaser.sources.services import subscribe_with_status

USERNAME_PATTERN = r"^loadtest-[0-9]+$"
SOURCE_HOST_SUFFIX = ".loadtest.example.org"
SOURCE_URL = "https://feed-{number}" + SOURCE_HOST_SUFFIX + "/rss.xml"
# Anchored, so an address that merely mentions the host (in a query string, say) is not ours.
SOURCE_URL_PATTERN = r"^https://feed-[0-9]+\.loadtest\.example\.org/"
SUBSCRIPTIONS_PER_USER = 200  # the design's per-workspace size (§5)
SEEDED_ARTICLE_PREFIX = "loadtest-article-"
BULK_BATCH_SIZE = 1000

# Words the canned feeds' titles use, so a polling round files real matches.
WORDLIST = (
    "ransomware",
    "phishing",
    "malware",
    "botnet",
    "exploit",
    "vulnerability",
    "backdoor",
    "spyware",
    "trojan",
    "rootkit",
    "firmware",
    "credential",
    "breach",
    "cipher",
    "patch",
    "sandbox",
    "payload",
    "keylogger",
    "worm",
    "skimmer",
)


class SeedRefused(Exception):
    """Seeding would touch a database that holds real data; the message says why."""


@dataclass(frozen=True)
class SeedPlan:
    users: int
    sources: int
    items_per_workspace: int
    allow_admin: bool = False


def load_test_users():
    """Users the seed made: its name pattern and no password. A real account that happens to
    be called ``loadtest-3`` has a password, so it is never taken for one of ours."""
    named = User.objects.filter(username__regex=USERNAME_PATTERN)
    return named.filter(password__startswith=UNUSABLE_PASSWORD_PREFIX)


def load_test_sources():
    """Sources the seed made, by the address it stores in ``display_url`` (the subscription
    service writes it from the address). The regex lookup works on all three databases."""
    return Source.objects.filter(display_url__regex=SOURCE_URL_PATTERN)


def source_url(number: int) -> str:
    return SOURCE_URL.format(number=number)


def check_can_seed(*, allow_admin: bool) -> None:
    """Raise SeedRefused unless the database holds nothing but load-test users; with
    ``allow_admin`` also one active superuser (the bootstrap administrator). Runs before any
    write."""
    others = list(User.objects.exclude(pk__in=load_test_users().values("pk")))
    if not _only_the_administrator(others, allow_admin):
        raise SeedRefused("The database has other users; the load test seeds only an empty one.")
    if load_test_users().exists():
        raise SeedRefused("Load-test data is already there; run with --remove first.")


def _only_the_administrator(others: list, allow_admin: bool) -> bool:
    if not others:
        return True
    if not allow_admin or len(others) > 1:
        return False
    administrator = others[0]
    return administrator.is_superuser and administrator.is_active


@transaction.atomic
def seed(plan: SeedPlan) -> None:
    if plan.users < 1 or plan.sources < 1:
        raise SeedRefused("--users and --sources must each be at least 1.")
    check_can_seed(allow_admin=plan.allow_admin)
    workspaces = [_create_workspace(number) for number in range(1, plan.users + 1)]
    for index, workspace in enumerate(workspaces):
        _subscribe(workspace, _source_numbers(index, plan))
    article_ids = _create_articles(plan.items_per_workspace)
    for workspace in workspaces:
        _create_inbox_items(workspace, article_ids)


def remove() -> None:
    """Delete the load-test users (their workspaces and everything in them go with them), then
    the load-test sources nobody else subscribes to."""
    with transaction.atomic():
        for user in load_test_users():
            user.delete()
        load_test_sources().filter(subscriptions__isnull=True).delete()


def _create_workspace(number: int):
    """A user who cannot sign in (no password), with the personal workspace's general list."""
    user = User.objects.create_user(f"loadtest-{number}")
    workspace = user.personal_workspace
    general_list = ensure_general_list(workspace)
    for term in WORDLIST:
        add_keyword(general_list, Keyword(term=term))
    return workspace


def _source_numbers(user_index: int, plan: SeedPlan) -> list[int]:
    """The sources one user subscribes to: a window of the shared sources that starts further
    along for each user, so every source has several subscribers."""
    count = min(SUBSCRIPTIONS_PER_USER, plan.sources)
    start = user_index * plan.sources // plan.users
    return [(start + offset) % plan.sources + 1 for offset in range(count)]


def _subscribe(workspace, numbers: list[int]) -> None:
    for number in numbers:
        subscribe_with_status(
            workspace,
            "rss",
            {"url": source_url(number)},
            fetch_now=False,
            check_quota=False,
        )


# The inserts below use bulk_create in batches: one insert per row is 100,000 round trips for
# the full size (20 workspaces of 5,000 items), which is minutes where the batches take seconds.
def _create_articles(count: int) -> list[int]:
    """Stored articles the inbox items point at, spread over the load-test sources and shared
    by every workspace; returns their ids."""
    source_ids = list(load_test_sources().order_by("id").values_list("id", flat=True))
    now = timezone.now()
    articles = [_article(index, source_ids[index % len(source_ids)], now) for index in range(count)]
    Article.objects.bulk_create(articles, batch_size=BULK_BATCH_SIZE)
    # Read the ids back: not every database returns them from a bulk insert.
    stored = Article.objects.filter(dedup_id__startswith=SEEDED_ARTICLE_PREFIX)
    return list(stored.order_by("id").values_list("id", flat=True))


def _article(index: int, source_id: int, now) -> Article:
    title = f"{WORDLIST[index % len(WORDLIST)]} advisory {index}"
    return Article(
        source_id=source_id,
        dedup_id=f"{SEEDED_ARTICLE_PREFIX}{index}",
        title=title,
        link=f"https://articles{SOURCE_HOST_SUFFIX}/{index}",
        html=f"<p>{title}</p>",
        text=title,
        published_at=now,
        content_hash=sha256_hex(title),
    )


def _create_inbox_items(workspace, article_ids: list[int]) -> None:
    subscriptions = list(Subscription.objects.filter(workspace=workspace))
    now = timezone.now()
    items = [
        InboxItem(
            workspace=workspace,
            article_id=article_id,
            # The inbox page does not check that the item's source is the subscription's.
            subscription=subscriptions[index % len(subscriptions)],
            matched_terms=[WORDLIST[index % len(WORDLIST)]],
            score=1,
            matched_at=now - timedelta(minutes=index),
        )
        for index, article_id in enumerate(article_ids)
    ]
    InboxItem.objects.bulk_create(items, batch_size=BULK_BATCH_SIZE)
