"""The GitHub Security Advisories source type (the global advisory database REST endpoint)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from html import escape
from json import JSONDecodeError, loads
from urllib.parse import urlencode

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from rssphaser.core.forms import error_messages
from rssphaser.sources.adapters.base import (
    FetchResult,
    NormalizedItem,
    SeverityFact,
    SourceAdapter,
)
from rssphaser.sources.adapters.common import ERROR_STATUS_START, retry_after_seconds
from rssphaser.sources.content import extract_identifiers, safe_link, sanitize_html
from rssphaser.sources.errors import FetchError
from rssphaser.sources.http import HttpResult, SafeHttpClient

API_ROOT = "https://api.github.com/"
ADVISORIES_URL = API_ROOT + "advisories"
MAX_PAGES = 5
PAGE_SIZE = 100
FIRST_POLL_LOOKBACK = timedelta(days=7)
MIN_RATE_LIMIT_WAIT_SECONDS = 60
RATE_LIMIT_STATUSES = (403, 429)
AUTHOR = "GitHub Advisory Database"

TYPE_CHOICES = [("reviewed", "reviewed"), ("malware", "malware"), ("unreviewed", "unreviewed")]
SEVERITY_CHOICES = [(value, value) for value in ("", "low", "medium", "high", "critical")]
ECOSYSTEMS = (
    "actions composer erlang go maven npm nuget other pip pub rubygems rust swift"
).split()
ECOSYSTEM_CHOICES = [("", "")] + [(value, value) for value in ECOSYSTEMS]


class GitHubError(FetchError):
    """GitHub answered with something the adapter cannot use; carries an optional retry delay."""

    def __init__(self, message: str, retry_after_seconds: int | None = None):
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class GitHubAdvisoriesConfigForm(forms.Form):
    """The form for adding an advisory source: a filter set that keeps the stream small."""

    type = forms.ChoiceField(label=_("Advisory type"), choices=TYPE_CHOICES, required=False)
    ecosystem = forms.ChoiceField(label=_("Ecosystem"), choices=ECOSYSTEM_CHOICES, required=False)
    severity = forms.ChoiceField(label=_("Severity"), choices=SEVERITY_CHOICES, required=False)

    def clean(self):
        cleaned = super().clean()
        if not cleaned.get("ecosystem") and not cleaned.get("severity"):
            raise ValidationError(_("Choose an ecosystem or a severity."))
        return cleaned


class GitHubAdvisoriesAdapter(SourceAdapter):
    """Reads new and updated advisories from the GitHub REST API through the safe HTTP client."""

    kind = "github_advisories"
    label = "GitHub Security Advisories"
    minimum_interval_minutes = 30
    sample_config = {"type": "reviewed", "severity": "critical"}

    def __init__(self, clock: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self._clock = clock

    def config_form_class(self) -> type[forms.Form]:
        return GitHubAdvisoriesConfigForm

    def canonical_config(self, raw: dict) -> dict:
        form = GitHubAdvisoriesConfigForm(raw)
        if not form.is_valid():
            raise ValidationError(error_messages(form))
        config = {"type": form.cleaned_data["type"] or "reviewed"}
        for name in ("ecosystem", "severity"):
            if form.cleaned_data[name]:
                config[name] = form.cleaned_data[name]
        return config

    def display_url(self, config: dict) -> str:
        return ADVISORIES_URL

    def fetch(self, source, http: SafeHttpClient) -> FetchResult:
        now = self._clock()
        updated_since = _updated_since(source.cursor, now)
        try:
            advisories = self._new_advisories(http, source.config, updated_since, now)
        except GitHubError as error:
            return FetchResult(
                "error", error=str(error), retry_after_seconds=error.retry_after_seconds
            )
        except FetchError as error:
            return FetchResult("error", error=str(error))
        newest = _newest_update(updated_since, advisories)
        items, skipped = _readable_items(advisories)
        state = {"updated_since": newest.isoformat()}
        return FetchResult(
            "ok",
            items=items,
            state=state,
            skipped_items=skipped,
            severity_facts=_severity_facts(advisories),
        )

    def _new_advisories(self, http, config: dict, updated_since: datetime, now: datetime):
        """Advisories updated after ``updated_since``, newest first, following up to 5 pages."""
        headers = _request_headers()
        url = _first_page_url(config)
        collected = []
        for _page in range(MAX_PAGES):
            page, next_url = self._get_page(http, url, headers, now)
            for advisory in page:
                updated_at = _updated_at(advisory)
                if updated_at is not None and updated_at <= updated_since:
                    return collected
                collected.append(advisory)  # an unreadable one is kept, to be counted
            if next_url is None:
                break
            url = _checked_next_url(next_url)
        return collected

    def _get_page(self, http, url: str, headers: dict, now: datetime):
        """One page of advisories and the address of the next page, if any."""
        result = http.get(url, headers=headers)
        if result.status >= ERROR_STATUS_START:
            raise _error_for(result, now)
        try:
            advisories = loads(result.body)
        except (JSONDecodeError, UnicodeDecodeError):
            advisories = None
        if not isinstance(advisories, list):
            raise GitHubError("GitHub sent a response that is not a list of advisories")
        return advisories, _next_page_url(result.headers.get("link", ""))


def _updated_since(cursor: dict, now: datetime) -> datetime:
    """The stored cursor, or seven days ago on the first poll (or when the cursor is unusable)."""
    try:
        return datetime.fromisoformat(cursor["updated_since"])
    except (KeyError, TypeError, ValueError):
        return now - FIRST_POLL_LOOKBACK


def _updated_at(advisory) -> datetime | None:
    """The advisory's update time, or None when it has no readable, time-zoned one."""
    try:
        updated_at = datetime.fromisoformat(advisory["updated_at"])
    except (KeyError, TypeError, ValueError):
        return None
    if updated_at.tzinfo is None:
        return None
    return updated_at


def _newest_update(updated_since: datetime, advisories: list) -> datetime:
    """The cursor for the next poll: the latest update seen, never before the current cursor."""
    newest = updated_since
    for advisory in advisories:
        updated_at = _updated_at(advisory)
        if updated_at is not None:
            newest = max(newest, updated_at)
    return newest


def _readable_items(advisories: list) -> tuple[list[NormalizedItem], int]:
    """The advisories as items, and how many were skipped because a needed field is missing or
    malformed; one bad advisory must not fail the whole poll."""
    items = []
    skipped = 0
    for advisory in advisories:
        try:
            items.append(normalize_advisory(advisory))
        except (KeyError, TypeError, ValueError, AttributeError):
            skipped += 1
    return items, skipped


def _severity_facts(advisories: list) -> list[SeverityFact]:
    """A severity fact for the GHSA id and for the CVE id of every advisory that can be read;
    one bad advisory is simply left out (``_readable_items`` counts it)."""
    facts = []
    for advisory in advisories:
        try:
            facts.extend(_advisory_severity_facts(advisory))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return facts


def _advisory_severity_facts(advisory: dict) -> list[SeverityFact]:
    severity = advisory["severity"]
    score = _score(advisory)
    identifiers = [advisory["ghsa_id"]]
    if advisory.get("cve_id"):
        identifiers.append(advisory["cve_id"])
    return [SeverityFact(identifier, "github", severity, score) for identifier in identifiers]


def _score(advisory: dict) -> Decimal | None:
    score = (advisory.get("cvss") or {}).get("score")
    if score is None:
        return None
    return Decimal(str(score))


def _request_headers() -> dict:
    """The API headers; the token is added only when the instance has one."""
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if settings.GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {settings.GITHUB_TOKEN}"
    return headers


def _first_page_url(config: dict) -> str:
    query = {**config, "sort": "updated", "direction": "desc", "per_page": PAGE_SIZE}
    return f"{ADVISORIES_URL}?{urlencode(query)}"


def _next_page_url(link_header: str) -> str | None:
    """The address marked rel="next" in a Link header, or None on the last page."""
    for link in link_header.split(","):
        address, _separator, parameters = link.partition(";")
        if 'rel="next"' in parameters:
            return address.strip().strip("<>")
    return None


def _checked_next_url(url: str) -> str:
    """The next page address, refused unless it is on the API host: the token goes with it."""
    if not url.startswith(API_ROOT):
        raise GitHubError("GitHub sent a next-page link to another address")
    return url


def _error_for(result: HttpResult, now: datetime) -> GitHubError:
    """The error for a failed response; a spent rate limit says when to come back."""
    is_rate_limited = result.status in RATE_LIMIT_STATUSES
    is_spent = result.headers.get("x-ratelimit-remaining") == "0"
    if is_rate_limited and is_spent:
        return GitHubError("GitHub rate limit reached", _seconds_until_reset(result, now))
    return GitHubError(f"HTTP {result.status}", retry_after_seconds(result))


def _seconds_until_reset(result: HttpResult, now: datetime) -> int:
    """Seconds until the rate limit resets (a Unix time), never less than a minute."""
    reset = result.headers.get("x-ratelimit-reset", "")
    if not (reset.isascii() and reset.isdigit()):
        return MIN_RATE_LIMIT_WAIT_SECONDS
    return max(int(reset) - int(now.timestamp()), MIN_RATE_LIMIT_WAIT_SECONDS)


def normalize_advisory(advisory: dict) -> NormalizedItem:
    """Turn one advisory from the API into the item every adapter produces."""
    ghsa_id = advisory["ghsa_id"]
    paragraphs = _paragraphs(advisory)
    html = "".join(f"<p>{escape(paragraph)}</p>" for paragraph in paragraphs)
    return NormalizedItem(
        dedup_id=ghsa_id,
        title=advisory["summary"],
        link=safe_link(advisory["html_url"]),
        html=sanitize_html(html),
        text="\n".join(paragraphs),
        author=AUTHOR,
        published=datetime.fromisoformat(advisory["published_at"]),
        identifiers=extract_identifiers(f"{ghsa_id} {advisory.get('cve_id') or ''}"),
        extra=_extra(advisory),
    )


def _paragraphs(advisory: dict) -> list[str]:
    """Summary, description, severity and affected packages; empty parts are left out."""
    parts = [advisory["summary"], advisory.get("description") or ""]
    parts.append(f"Severity: {advisory['severity']}")
    parts.extend(_affected_line(vulnerability) for vulnerability in advisory["vulnerabilities"])
    return [part for part in parts if part]


def _affected_line(vulnerability: dict) -> str:
    package = vulnerability.get("package") or {}
    line = f"Affected: {package.get('ecosystem', '')}/{package.get('name', '')}"
    version_range = vulnerability.get("vulnerable_version_range")
    if version_range:
        line += f" {version_range}"
    patched = vulnerability.get("first_patched_version")
    if patched:
        line += f" (fixed in {patched})"
    return line


def _extra(advisory: dict) -> dict:
    extra = {
        "severity": advisory["severity"],
        "updated_at": advisory["updated_at"],
        "withdrawn": bool(advisory.get("withdrawn_at")),
    }
    score = (advisory.get("cvss") or {}).get("score")
    if score is not None:
        extra["cvss_score"] = score
    return extra
