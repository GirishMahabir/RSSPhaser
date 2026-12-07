"""Literal keyword matching. Pure Python, no database, no regular expressions."""

import unicodedata
from dataclasses import dataclass


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def normalized_key(text: str) -> str:
    """The form in which names and terms people type are compared: trimmed, then normalized."""
    return normalize(text.strip())


@dataclass(frozen=True)
class Term:
    display: str
    needle: str
    mode: str
    weight: int = 1

    @classmethod
    def of(cls, display: str, mode: str = "word", weight: int = 1) -> "Term":
        return cls(display, normalized_key(display), mode, weight)


@dataclass(frozen=True)
class ListRule:
    list_id: int
    include: tuple[Term, ...]
    exclude: tuple[Term, ...]


@dataclass(frozen=True)
class RuleSet:
    lists: tuple[ListRule, ...]
    keep_all: bool = False

    @property
    def has_include_terms(self) -> bool:
        return any(rule.include for rule in self.lists)


@dataclass(frozen=True)
class MatchResult:
    terms: tuple[str, ...]
    score: int
    list_ids: tuple[int, ...]


def _whole_word_contains(haystack: str, needle: str) -> bool:
    start = 0
    size = len(needle)
    while True:
        i = haystack.find(needle, start)
        if i == -1:
            return False
        before_ok = i == 0 or not haystack[i - 1].isalnum()
        end = i + size
        after_ok = end >= len(haystack) or not haystack[end].isalnum()
        if before_ok and after_ok:
            return True
        start = i + 1


def term_in(term: Term, normalized_text: str) -> bool:
    if not term.needle:
        return False
    if term.mode == "word":
        return _whole_word_contains(normalized_text, term.needle)
    return term.needle in normalized_text


def match(rule_set: RuleSet, title: str, text: str) -> MatchResult | None:
    if rule_set.keep_all:
        return MatchResult((), 0, ())
    haystacks = (normalize(title), normalize(text))

    def found(term: Term) -> bool:
        return any(term_in(term, h) for h in haystacks)

    seen: set[tuple[str, str]] = set()
    displays: list[str] = []
    score = 0
    list_ids: list[int] = []
    for rule in rule_set.lists:
        matched = [t for t in rule.include if found(t)]
        if not matched or any(found(t) for t in rule.exclude):
            continue
        list_ids.append(rule.list_id)
        for term in matched:
            key = (term.needle, term.mode)
            if key not in seen:
                seen.add(key)
                displays.append(term.display)
                score += term.weight
    if not list_ids:
        return None
    return MatchResult(tuple(displays), score, tuple(list_ids))
