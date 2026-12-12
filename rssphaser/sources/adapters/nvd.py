"""The NVD CVE API source type: time windows, paging, request pacing and the API key."""

import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from rssphaser.core.forms import error_messages
from rssphaser.sources.adapters.base import FetchResult, NormalizedItem, SeverityFact, SourceAdapter
from rssphaser.sources.adapters.common import (
    ERROR_STATUS_START,
    FIRST_POLL_LOOKBACK,
    RATE_LIMIT_STATUSES,
    UNREADABLE_RECORD_ERRORS,
    parse_json_body,
    retry_after_seconds,
)
from rssphaser.sources.adapters.nvd_records import normalize_cve, severity_fact
from rssphaser.sources.errors import FetchError
from rssphaser.sources.http import HttpResult, SafeHttpClient

API_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
# Well below the 2,000 maximum so a page stays under the 10 MB client cap (confirm at build).
PAGE_SIZE = 500
MAX_RESULTS_PER_POLL = 5000
MAX_WINDOW = timedelta(days=120)
MIN_WINDOW = timedelta(hours=1)
DELAY_WITHOUT_KEY = 6.0
DELAY_WITH_KEY = 1.0
# NVD answers 503 as well as 403 and 429 when it refuses a client.
NVD_REFUSAL_STATUSES = (*RATE_LIMIT_STATUSES, 503)
RATE_LIMIT_WAIT_SECONDS = 600
NOT_A_CVE_PAGE = "NVD sent a response that is not a CVE page"

SEVERITY_CHOICES = [(value, value) for value in ("", "low", "medium", "high", "critical")]


class NvdError(FetchError):
    """NVD answered with something the adapter cannot use; carries an optional retry delay."""

    def __init__(self, message: str, retry_after_seconds: int | None = None):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class RequestPacer:
    """Keeps requests at least ``delay`` seconds apart, whichever source makes them."""

    def __init__(self, sleep=time.sleep, clock=time.monotonic):
        self._sleep = sleep
        self._clock = clock
        self._lock = threading.Lock()
        self._last_end = None

    @contextmanager
    def turn(self, delay: float):
        """Wait for the delay after the previous request, hold the lock, record the end."""
        with self._lock:
            self._wait(delay)
            try:
                yield
            finally:
                self._last_end = self._clock()

    def _wait(self, delay: float) -> None:
        if self._last_end is None:
            return
        remaining = self._last_end + delay - self._clock()
        if remaining > 0:
            self._sleep(remaining)


# One for the whole scheduler process: NVD limits the client, not the source.
NVD_PACER = RequestPacer()


class NvdConfigForm(forms.Form):
    """The form for adding an NVD source: an optional severity filter."""

    severity = forms.ChoiceField(label=_("Severity"), choices=SEVERITY_CHOICES, required=False)


class Page:
    """One parsed answer: its CVE records, the overall total and the page size."""

    def __init__(self, body):
        self.records = body["vulnerabilities"]
        self.total = body["totalResults"]
        self.per_page = body["resultsPerPage"]


class NvdAdapter(SourceAdapter):
    """Reads CVEs modified since the last poll, window by window, from the NVD CVE API."""

    kind = "nvd"
    label = "NVD CVE API"
    minimum_interval_minutes = 60
    sample_config = {"severity": "critical"}

    def __init__(
        self,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        pacer: RequestPacer = NVD_PACER,
    ):
        self._clock = clock
        self._pacer = pacer

    def config_form_class(self) -> type[forms.Form]:
        return NvdConfigForm

    def canonical_config(self, raw: dict) -> dict:
        form = NvdConfigForm(raw)
        if not form.is_valid():
            raise ValidationError(error_messages(form))
        severity = form.cleaned_data["severity"]
        return {"severity": severity} if severity else {}

    def display_url(self, config: dict) -> str:
        return API_URL

    def fetch(self, source, http: SafeHttpClient) -> FetchResult:
        now = self._clock()
        window_start = _window_start(source.cursor, now)
        try:
            window_end, records, is_stable = self._read_window(
                http, source.config, window_start, now
            )
        except NvdError as error:
            return FetchResult(
                "error", error=str(error), retry_after_seconds=error.retry_after_seconds
            )
        except FetchError as error:
            return FetchResult("error", error=str(error))
        items, facts, skipped = _items_and_facts(records)
        # A window that shifted while paging is read again next poll; the pipeline deduplicates.
        next_start = window_end if is_stable else window_start
        return FetchResult(
            "ok",
            items=items,
            state={"window_start": next_start.isoformat()},
            skipped_items=skipped,
            severity_facts=facts,
        )

    def _read_window(self, http, config: dict, window_start: datetime, now: datetime):
        """The window end, every record of the window and whether the total stayed the same."""
        window_end = min(now, window_start + MAX_WINDOW)
        while True:
            first = self._get_page(http, config, window_start, window_end, 0)
            if not _is_too_big(first, window_start, window_end):
                break
            window_end = _halved(window_start, window_end)
        records = list(first.records)
        is_stable = True
        start_index = first.per_page
        while start_index < first.total:
            page = self._get_page(http, config, window_start, window_end, start_index)
            records.extend(page.records)
            is_stable = is_stable and page.total == first.total
            start_index += page.per_page
        return window_end, records, is_stable

    def _get_page(self, http, config, window_start, window_end, start_index: int) -> Page:
        url = _page_url(config, window_start, window_end, start_index)
        headers = _request_headers()
        delay = DELAY_WITH_KEY if headers else DELAY_WITHOUT_KEY
        with self._pacer.turn(delay):
            result = http.get(url, headers=headers)
        if result.status >= ERROR_STATUS_START:
            raise _error_for(result)
        return _parse_page(result)


def _window_start(cursor: dict, now: datetime) -> datetime:
    """The stored window start, or seven days ago on the first poll (or when it is unusable)."""
    try:
        start = datetime.fromisoformat(cursor["window_start"])
    except UNREADABLE_RECORD_ERRORS:
        return now - FIRST_POLL_LOOKBACK
    if start.tzinfo is None or start > now:
        return now - FIRST_POLL_LOOKBACK
    return start


def _is_too_big(page: Page, window_start: datetime, window_end: datetime) -> bool:
    """At MIN_WINDOW the window is read whole, whatever the total: skipping would lose records."""
    return page.total > MAX_RESULTS_PER_POLL and window_end - window_start > MIN_WINDOW


def _halved(window_start: datetime, window_end: datetime) -> datetime:
    half = (window_end - window_start) / 2
    return window_start + max(half, MIN_WINDOW)


def _page_url(config: dict, window_start, window_end, start_index: int) -> str:
    query = {
        "lastModStartDate": window_start.isoformat(timespec="seconds"),
        "lastModEndDate": window_end.isoformat(timespec="seconds"),
        "resultsPerPage": PAGE_SIZE,
        "startIndex": start_index,
    }
    if config.get("severity"):
        query["cvssV3Severity"] = config["severity"].upper()
    return f"{API_URL}?{urlencode(query)}"


def _request_headers() -> dict:
    """The API key header, only when the instance has a key."""
    if settings.NVD_API_KEY:
        return {"apiKey": settings.NVD_API_KEY}
    return {}


def _error_for(result: HttpResult) -> NvdError:
    """The error for a failed response; the message never carries request headers."""
    wait = retry_after_seconds(result)
    if result.status in NVD_REFUSAL_STATUSES:
        message = f"NVD rate limit or refusal (HTTP {result.status})"
        return NvdError(message, wait or RATE_LIMIT_WAIT_SECONDS)
    return NvdError(f"HTTP {result.status}", wait)


def _parse_page(result: HttpResult) -> Page:
    body = parse_json_body(result)
    if not _is_cve_page(body):
        raise NvdError(NOT_A_CVE_PAGE)
    return Page(body)


def _is_cve_page(body) -> bool:
    if not isinstance(body, dict):
        return False
    if not isinstance(body.get("vulnerabilities"), list):
        return False
    per_page = body.get("resultsPerPage")
    return _is_count(body.get("totalResults")) and _is_count(per_page) and per_page >= 1


def _is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _items_and_facts(records: list) -> tuple[list[NormalizedItem], list[SeverityFact], int]:
    """Items and facts of the readable records; one bad record is counted, not fatal."""
    items = []
    facts = []
    skipped = 0
    for record in records:
        try:
            cve = record["cve"]
            item = normalize_cve(cve)
            fact = severity_fact(cve)
        except UNREADABLE_RECORD_ERRORS:
            skipped += 1
            continue
        items.append(item)
        if fact is not None:
            facts.append(fact)
    return items, facts, skipped
