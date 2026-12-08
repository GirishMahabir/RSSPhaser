"""Per-caller limits on expensive actions.

Counts live in the database, which every web worker shares. A fixed window is enough
here: a caller can at worst make twice the limit around a window boundary.
"""

import time
from functools import wraps
from typing import NamedTuple

from django.db import IntegrityError, transaction
from django.db.models import F
from django.shortcuts import render

from rssphaser.core.models import ThrottleCounter
from rssphaser.core.net import client_ip


class Limit(NamedTuple):
    scope: str
    limit: int
    window_seconds: int


# Wordlist and source test previews share one count: both read the stored articles.
PREVIEW = Limit("preview", 30, 10 * 60)
DISCOVERY = Limit("discovery", 20, 10 * 60)
OPML_IMPORT = Limit("opml-import", 10, 60 * 60)
DATA_EXPORT = Limit("data-export", 5, 60 * 60)
ADD_BY_LINK = Limit("add-by-link", 20, 10 * 60)  # each use fetches a page for the member
APPLY_RULE = Limit("apply-rule", 10, 10 * 60)  # each use scans a week of the inbox
SHARE = Limit("share", 30, 10 * 60)  # each use tells whether an account exists
DIGEST_TEST = Limit("digest-test", 10, 60 * 60)  # each use sends a real email
UNSUBSCRIBE = Limit("unsubscribe", 30, 10 * 60)  # public page: anyone can try tokens

# Counters of windows older than this are of no use any more (see retention.prune).
LONGEST_WINDOW_SECONDS = max(
    rule.window_seconds
    for rule in (
        PREVIEW,
        DISCOVERY,
        OPML_IMPORT,
        DATA_EXPORT,
        ADD_BY_LINK,
        APPLY_RULE,
        SHARE,
        DIGEST_TEST,
        UNSUBSCRIBE,
    )
)


# Times here are epoch seconds (floats), not datetimes: a window is a number of seconds, and its
# start is plain integer arithmetic (``now // window * window``). Callers with datetimes, such
# as retention, convert with ``.timestamp()``.
def _now(now: float | None) -> float:
    return time.time() if now is None else now


def allow(scope: str, key: str, *, limit: int, window_seconds: int, now: float | None = None):
    """Count one use of ``scope`` by ``key``; False once ``limit`` uses fit no longer.

    ``now`` (seconds since the epoch) is a parameter so tests need not wait for a window.
    """
    window_start = int(_now(now) // window_seconds) * window_seconds
    return _count_use(f"{scope}:{key}", window_start) <= limit


def _count_use(key: str, window_start: int) -> int:
    """Add one use to the counter of this window and return the count after it.

    The increment is a single UPDATE, so workers counting at the same moment lose nothing.
    """
    counters = ThrottleCounter.objects.filter(key=key, window_start=window_start)
    if not _increment(counters):
        _first_use(key, window_start)
        _increment(counters)  # the row starts at 0, so this use is counted exactly once
    return counters.values_list("count", flat=True).get()


def _increment(counters) -> int:
    """Rows changed: 0 when this window has no counter yet."""
    return counters.update(count=F("count") + 1)


def _first_use(key: str, window_start: int) -> None:
    """Create the window's counter; another worker may have created it a moment ago."""
    try:
        with transaction.atomic():  # a savepoint: the failed insert must not poison a caller's
            ThrottleCounter.objects.create(key=key, window_start=window_start, count=0)
    except IntegrityError:
        pass


def seconds_until_window_ends(window_seconds: int, now: float | None = None) -> int:
    """When the counter restarts, so the earliest a caller can try again."""
    return window_seconds - int(_now(now) % window_seconds)


def caller_key(request) -> str:
    """Who is counted: the signed-in user, else the client address."""
    if request.user.is_authenticated:
        return f"user:{request.user.pk}"
    return f"ip:{client_ip(request)}"


def allow_request(request, rule: Limit) -> bool:
    return allow(
        rule.scope, caller_key(request), limit=rule.limit, window_seconds=rule.window_seconds
    )


def too_many_requests(request, rule: Limit):
    """The 429 page (only its message for htmx, which swaps it into the page)."""
    template = "429.html"
    if request.htmx:
        template = "includes/_too_many_requests.html"
    response = render(request, template, status=429)
    response["Retry-After"] = str(seconds_until_window_ends(rule.window_seconds))
    return response


def throttled(rule: Limit):
    """View decorator: answers 429 once the caller used up the rule's calls per window."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not allow_request(request, rule):
                return too_many_requests(request, rule)
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
