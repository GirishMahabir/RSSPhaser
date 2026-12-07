from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.utils import timezone

from rssphaser.articles.models import RecentItem
from rssphaser.filtering.engine import ListRule, RuleSet, Term, match, normalized_key
from rssphaser.filtering.models import Keyword, KeywordList, validate_list_name
from rssphaser.sources.content import safe_link
from rssphaser.sources.models import Subscription

GENERAL_LIST_NAME = "General"
PREVIEW_DAYS = 7
PREVIEW_MAX_ITEMS = 5000
PREVIEW_MAX_SAMPLES = 20


class ProtectedListError(Exception):
    """Raised when a change would rename or delete a workspace's general list."""


def ensure_general_list(workspace) -> KeywordList:
    if workspace.general_list is not None:
        return workspace.general_list
    keyword_list, _ = KeywordList.objects.get_or_create(
        workspace=workspace,
        name_key=normalized_key(GENERAL_LIST_NAME),
        defaults={"name": GENERAL_LIST_NAME},
    )
    workspace.general_list = keyword_list
    workspace.save(update_fields=["general_list"])
    return keyword_list


def compile_lists(lists: Iterable[KeywordList], *, keep_all: bool = False) -> RuleSet:
    """Build a RuleSet from enabled keywords. Expects `keywords` prefetched on each list."""
    rules = []
    for keyword_list in lists:
        include, exclude = [], []
        for keyword in keyword_list.keywords.all():
            if not keyword.enabled:
                continue
            term = Term.of(keyword.term, keyword.mode, keyword.weight)
            (exclude if keyword.kind == Keyword.Kind.EXCLUDE else include).append(term)
        rules.append(ListRule(keyword_list.pk, tuple(include), tuple(exclude)))
    return RuleSet(tuple(rules), keep_all)


def is_general_list(keyword_list: KeywordList) -> bool:
    return keyword_list.pk == keyword_list.workspace.general_list_id


def create_list(workspace, name: str) -> KeywordList:
    """Create a list; raises ValidationError when the name's key does not fit."""
    validate_list_name(name)
    return KeywordList.objects.create(workspace=workspace, name=name.strip())


def rename_list(keyword_list: KeywordList, name: str) -> None:
    if is_general_list(keyword_list):
        raise ProtectedListError
    validate_list_name(name)
    keyword_list.name = name.strip()
    keyword_list.save(update_fields=["name"])


def subscriptions_using(keyword_list: KeywordList):
    """Subscriptions that apply this list, with their sources loaded."""
    return keyword_list.subscriptions.select_related("source").order_by("label")


def delete_list(keyword_list: KeywordList) -> None:
    """Delete the list and its terms; deleting also detaches it from every subscription."""
    if is_general_list(keyword_list):
        raise ProtectedListError
    keyword_list.delete()


def toggle_keyword(keyword: Keyword) -> None:
    keyword.enabled = not keyword.enabled
    keyword.save(update_fields=["enabled"])


@dataclass(frozen=True)
class RejectedLine:
    line: str
    reason: str


@dataclass(frozen=True)
class BulkResult:
    saved: int
    rejected: tuple[RejectedLine, ...]


def _split_weight(line: str) -> tuple[str, int]:
    """Split "term:3" into ("term", 3); a line without a numeric suffix keeps weight 1."""
    term, separator, suffix = line.rpartition(":")
    if separator and suffix.strip().isdecimal():
        return term, int(suffix)
    return line, 1


def add_keywords_from_text(keyword_list: KeywordList, text: str, *, mode: str, kind: str):
    """Save one term per non-empty line, skipping and reporting the lines that fail validation."""
    valid = []
    rejected = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        term, weight = _split_weight(line)
        keyword = Keyword(
            keyword_list=keyword_list, term=term.strip(), mode=mode, kind=kind, weight=weight
        )
        try:
            keyword.full_clean(exclude=["keyword_list"])  # the list is known to exist
        except ValidationError as error:
            rejected.append(RejectedLine(line, " ".join(error.messages)))
        else:
            valid.append(keyword)
    Keyword.objects.bulk_create(valid)
    return BulkResult(saved=len(valid), rejected=tuple(rejected))


@dataclass(frozen=True)
class PreviewSample:
    title: str
    link: str
    terms: tuple[str, ...]


@dataclass(frozen=True)
class PreviewResult:
    examined: int
    matched: int
    samples: tuple[PreviewSample, ...]


def preview_recent_items(sources, rule_set: RuleSet) -> PreviewResult:
    """Run the rules over the last seven days of recent items of ``sources`` (a queryset)."""
    since = timezone.now() - timedelta(days=PREVIEW_DAYS)
    items = (
        RecentItem.objects.filter(source__in=sources, fetched_at__gte=since)
        .order_by("-fetched_at", "-id")
        .only("title", "excerpt", "link")[:PREVIEW_MAX_ITEMS]
    )
    matched = 0
    samples = []
    examined = 0
    for item in items:
        examined += 1
        result = match(rule_set, item.title, item.excerpt)
        if result is None:
            continue
        matched += 1
        if len(samples) < PREVIEW_MAX_SAMPLES:
            samples.append(PreviewSample(item.title, safe_link(item.link), result.terms))
    return PreviewResult(examined, matched, tuple(samples))


def preview_list(keyword_list: KeywordList) -> PreviewResult:
    """Run this list alone over the workspace's recent items of the last seven days."""
    subscribed = Subscription.objects.filter(workspace=keyword_list.workspace)
    return preview_recent_items(subscribed.values("source"), compile_lists([keyword_list]))
