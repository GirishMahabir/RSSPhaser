from collections.abc import Iterable
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, OuterRef, QuerySet, Subquery
from django.db.models.functions import Coalesce

from rssphaser.core.quotas import check_room, room_left
from rssphaser.filtering.engine import ListRule, RuleSet, Term, normalized_key
from rssphaser.filtering.models import Keyword, KeywordList, validate_list_name

GENERAL_LIST_NAME = "General"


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
            if keyword.kind == Keyword.Kind.EXCLUDE:
                exclude.append(term)
            else:
                include.append(term)
        rules.append(ListRule(keyword_list.pk, tuple(include), tuple(exclude)))
    return RuleSet(tuple(rules), keep_all)


def is_general_list(keyword_list: KeywordList) -> bool:
    return keyword_list.pk == keyword_list.workspace.general_list_id


def create_list(workspace, name: str) -> KeywordList:
    """Create a list; raises ValidationError when the name's key does not fit or the workspace
    already has the most lists allowed (QuotaExceeded)."""
    validate_list_name(name)
    check_room("wordlists", used=KeywordList.objects.filter(workspace=workspace).count())
    return KeywordList.objects.create(workspace=workspace, name=name.strip())


def rename_list(keyword_list: KeywordList, name: str) -> None:
    if is_general_list(keyword_list):
        raise ProtectedListError
    validate_list_name(name)
    keyword_list.name = name.strip()
    keyword_list.save(update_fields=["name"])


def lists_with_counts(workspace) -> QuerySet[KeywordList]:
    """The workspace's lists by name, each with ``term_count`` and ``used_by_count`` (the
    subscriptions it is attached to)."""
    attachments = KeywordList.subscriptions.through.objects.all()
    return (
        KeywordList.objects.filter(workspace=workspace)
        .annotate(
            term_count=_count_per_list(Keyword.objects.all(), "keyword_list"),
            used_by_count=_count_per_list(attachments, "keywordlist"),
        )
        .order_by("name_key")
    )


def _count_per_list(rows: QuerySet, list_field: str) -> Coalesce:
    """A subquery counting the ``rows`` whose ``list_field`` is the outer list. A subquery per
    count, because joining terms and subscriptions together would multiply the rows."""
    counts = (
        rows.filter(**{list_field: OuterRef("pk")})
        .order_by()
        .values(list_field)
        .annotate(count=Count("pk"))
        .values("count")
    )
    return Coalesce(Subquery(counts), 0)


def subscriptions_using(keyword_list: KeywordList):
    """Subscriptions that apply this list, with their sources loaded."""
    return keyword_list.subscriptions.select_related("source").order_by("label")


def rules_using(keyword_list: KeywordList):
    """Auto-save rules that apply this list, with their target loaded. Read through the reverse
    relation so filtering does not import the library app."""
    return keyword_list.auto_save_rules.select_related("target").order_by("name")


def _disable_rules_left_without_list(keyword_list: KeywordList) -> None:
    """A rule with no list would match nothing, so a rule whose only list this is is switched
    off before the list goes (the link to the list is removed with it)."""
    rules = keyword_list.auto_save_rules.model.objects
    # Count over a fresh query: counting on keyword_list.auto_save_rules itself would only see
    # the one joined row of this list and report 1 for every rule.
    using_this_list = rules.filter(pk__in=keyword_list.auto_save_rules.values("pk"))
    only_list_ids = (
        using_this_list.annotate(list_count=Count("keyword_lists"))
        .filter(list_count=1)
        .values_list("pk", flat=True)
    )
    rules.filter(pk__in=list(only_list_ids)).update(enabled=False)


def delete_list(keyword_list: KeywordList) -> None:
    """Delete the list and its terms; deleting also detaches it from every subscription and
    switches off the auto-save rules it was the only list of."""
    if is_general_list(keyword_list):
        raise ProtectedListError
    with transaction.atomic():
        _disable_rules_left_without_list(keyword_list)
        keyword_list.delete()


def add_keyword(keyword_list: KeywordList, keyword: Keyword) -> None:
    """Save a validated term into the list; raises QuotaExceeded when the list is full."""
    check_room("terms", used=keyword_list.keywords.count())
    keyword.keyword_list = keyword_list
    keyword.save()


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
    skipped_for_quota: int = 0  # valid lines left out because the list is full


def _split_weight(line: str) -> tuple[str, int]:
    """Split "term:3" into ("term", 3); a line without a numeric suffix keeps weight 1."""
    term, separator, suffix = line.rpartition(":")
    if separator and suffix.strip().isdecimal():
        return term, int(suffix)
    return line, 1


def add_keywords_from_text(keyword_list: KeywordList, text: str, *, mode: str, kind: str):
    """Save one term per non-empty line, skipping and reporting the lines that fail validation.

    Stops at the list's term limit; the valid lines left over are counted in ``skipped_for_quota``.
    """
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
    room = room_left("terms", used=keyword_list.keywords.count())
    fits = valid if room is None else valid[:room]
    Keyword.objects.bulk_create(fits)
    return BulkResult(
        saved=len(fits),
        rejected=tuple(rejected),
        skipped_for_quota=len(valid) - len(fits),
    )
