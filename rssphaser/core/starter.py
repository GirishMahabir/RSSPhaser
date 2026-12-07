"""The starter pack: the sources and keywords of a v1 ``config.yaml``, added to a workspace."""

from dataclasses import dataclass
from pathlib import Path

import yaml
from django.conf import settings
from django.utils.translation import gettext as _

from rssphaser.core.quotas import QuotaExceeded
from rssphaser.filtering.engine import normalized_key
from rssphaser.filtering.models import Keyword
from rssphaser.filtering.services import add_keywords_from_text, ensure_general_list
from rssphaser.sources.adapters.rss import RSS_KIND
from rssphaser.sources.services import AdapterDisabledError, subscribe_with_status


@dataclass(frozen=True)
class StarterSource:
    name: str
    url: str
    enabled: bool


@dataclass(frozen=True)
class StarterKeyword:
    term: str
    mode: str
    enabled: bool


@dataclass(frozen=True)
class StarterResult:
    sources: int  # subscriptions added
    keywords: int  # terms added
    skipped_for_quota: int  # sources and terms left out because a limit was reached


@dataclass(frozen=True)
class StarterPack:
    sources: tuple[StarterSource, ...]
    keywords: tuple[StarterKeyword, ...]


def default_pack_path() -> Path:
    return Path(settings.BASE_DIR) / "config.yaml"


class StarterPackError(Exception):
    """The pack cannot be read or applied; the message is fit to show to the user."""


def load_starter_pack(path: str | Path) -> StarterPack:
    """Read the ``sources`` and ``keywords`` of a v1 config file; other settings are ignored."""
    try:
        with open(path, encoding="utf-8") as config_file:
            config = yaml.safe_load(config_file) or {}
    except OSError as error:
        reason = error.strerror or type(error).__name__
        raise StarterPackError(
            _("The starter pack cannot be read: %(reason)s") % {"reason": reason}
        ) from None
    except yaml.YAMLError:
        raise StarterPackError(_("The starter pack is not valid YAML.")) from None
    if not isinstance(config, dict):
        raise StarterPackError(_("The starter pack must be a YAML mapping."))
    sources = [_parse_source(entry) for entry in _entries(config, "sources")]
    keywords = [_parse_keyword(entry) for entry in _entries(config, "keywords")]
    return StarterPack(tuple(sources), tuple(keywords))


def _entries(config: dict, section: str) -> list[dict]:
    entries = config.get(section, [])
    if not isinstance(entries, list) or not all(isinstance(entry, dict) for entry in entries):
        raise StarterPackError(
            _("The starter pack's %(section)s must be a list.") % {"section": section}
        )
    return entries


def _required(entry: dict, key: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise StarterPackError(_("A starter pack entry is missing its %(key)s.") % {"key": key})
    return value


def _parse_source(entry: dict) -> StarterSource:
    return StarterSource(
        _required(entry, "name"), _required(entry, "url"), bool(entry.get("enabled", True))
    )


def _parse_keyword(entry: dict) -> StarterKeyword:
    term = _required(entry, "term")
    mode = entry.get("mode", Keyword.Mode.WORD)
    if mode not in Keyword.Mode.values:
        raise StarterPackError(
            _("The starter pack keyword %(term)s has an unknown mode: %(mode)s.")
            % {"term": term, "mode": mode}
        )
    return StarterKeyword(term, mode, bool(entry.get("enabled", True)))


def apply_starter_pack(workspace, pack: StarterPack) -> StarterResult:
    """Add the pack's enabled sources and keywords, up to the quotas.

    Raises StarterPackError when RSS sources are switched off.
    """
    try:
        sources, skipped_sources = _add_sources(workspace, pack.sources)
    except AdapterDisabledError:
        raise StarterPackError(_("RSS sources are switched off on this server.")) from None
    keywords, skipped_keywords = _add_keywords(workspace, pack.keywords)
    return StarterResult(sources, keywords, skipped_sources + skipped_keywords)


def _add_sources(workspace, sources) -> tuple[int, int]:
    """Subscribe to the enabled sources; returns (added, left out at the quota)."""
    wanted = [source for source in sources if source.enabled]
    added = 0
    for position, source in enumerate(wanted):
        try:
            _subscription, created = subscribe_with_status(
                workspace, RSS_KIND, {"url": source.url}, label=source.name
            )
        except QuotaExceeded:
            return added, len(wanted) - position
        if created:
            added += 1
    return added, 0


def _add_keywords(workspace, keywords) -> tuple[int, int]:
    """Add the new enabled keywords to the general list as include terms; returns (added, left
    out at the quota)."""
    general_list = ensure_general_list(workspace)
    known = _known_terms(general_list)
    added = skipped = 0
    for mode in Keyword.Mode.values:
        terms = _new_terms(keywords, mode, known)
        if terms:
            result = add_keywords_from_text(
                general_list, "\n".join(terms), mode=mode, kind=Keyword.Kind.INCLUDE
            )
            added += result.saved
            skipped += result.skipped_for_quota
    return added, skipped


def _known_terms(keyword_list) -> set[tuple[str, str]]:
    """The (key, mode) of every term the list has."""
    known = set()
    for term, mode in keyword_list.keywords.values_list("term", "mode"):
        known.add((normalized_key(term), mode))
    return known


def _new_terms(keywords, mode: str, known: set[tuple[str, str]]) -> list[str]:
    """The enabled pack terms of ``mode`` that the list does not have yet."""
    terms = []
    for keyword in keywords:
        is_wanted = keyword.enabled and keyword.mode == mode
        is_known = (normalized_key(keyword.term), mode) in known
        if is_wanted and not is_known:
            terms.append(keyword.term)
    return terms
