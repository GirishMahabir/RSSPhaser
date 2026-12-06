from collections.abc import Iterable

from rssphaser.filtering.engine import ListRule, RuleSet, Term, normalize
from rssphaser.filtering.models import Keyword, KeywordList

GENERAL_LIST_NAME = "General"


def ensure_general_list(workspace) -> KeywordList:
    if workspace.general_list is not None:
        return workspace.general_list
    keyword_list, _ = KeywordList.objects.get_or_create(
        workspace=workspace,
        name_key=normalize(GENERAL_LIST_NAME),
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
