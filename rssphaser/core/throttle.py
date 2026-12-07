"""Per-caller limits on expensive actions.

Counts live in the database cache, which every web worker shares. A fixed window is enough
here: a caller can at worst make twice the limit around a window boundary.
"""

import time
from functools import wraps
from typing import NamedTuple

from django.core.cache import cache
from django.shortcuts import render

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


def allow(scope: str, key: str, *, limit: int, window_seconds: int, now: float | None = None):
    """Count one use of ``scope`` by ``key``; False once ``limit`` uses fit no longer.

    ``now`` (seconds since the epoch) is a parameter so tests need not wait for a window.
    """
    window_number = int((time.time() if now is None else now) // window_seconds)
    cache_key = f"throttle:{scope}:{key}:{window_number}"
    cache.add(cache_key, 0, timeout=window_seconds)
    return cache.incr(cache_key) <= limit


def seconds_until_window_ends(window_seconds: int, now: float | None = None) -> int:
    """When the counter restarts, so the earliest a caller can try again."""
    now = time.time() if now is None else now
    return window_seconds - int(now % window_seconds)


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


def throttled(scope: str, limit: int, window_seconds: int):
    """View decorator: answers 429 once the caller used up ``limit`` calls per window."""
    rule = Limit(scope, limit, window_seconds)

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not allow_request(request, rule):
                return too_many_requests(request, rule)
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
