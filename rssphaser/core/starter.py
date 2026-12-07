"""The starter pack: the sources and keywords of a v1 ``config.yaml``, added to a workspace."""

from dataclasses import dataclass
from pathlib import Path

import yaml
from django.conf import settings

from rssphaser.filtering.engine import normalize
from rssphaser.filtering.models import Keyword
from rssphaser.filtering.services import add_keywords_from_text, ensure_general_list
from rssphaser.sources.services import subscribe_with_status

STARTER_SOURCE_KIND = "rss"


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
class StarterPack:
    sources: tuple[StarterSource, ...]
    keywords: tuple[StarterKeyword, ...]


def default_pack_path() -> Path:
    return Path(settings.BASE_DIR) / "config.yaml"


def load_starter_pack(path: str | Path) -> StarterPack:
    """Read the ``sources`` and ``keywords`` of a v1 config file; other settings are ignored."""
    with open(path, encoding="utf-8") as config_file:
        config = yaml.safe_load(config_file) or {}
    sources = [
        StarterSource(entry["name"], entry["url"], entry.get("enabled", True))
        for entry in config.get("sources", [])
    ]
    keywords = [
        StarterKeyword(
            entry["term"], entry.get("mode", Keyword.Mode.WORD), entry.get("enabled", True)
        )
        for entry in config.get("keywords", [])
    ]
    return StarterPack(tuple(sources), tuple(keywords))


def apply_starter_pack(workspace, pack: StarterPack) -> tuple[int, int]:
    """Add the pack's enabled sources and keywords; returns how many of each were new."""
    return _add_sources(workspace, pack.sources), _add_keywords(workspace, pack.keywords)


def _add_sources(workspace, sources) -> int:
    added = 0
    for source in sources:
        if not source.enabled:
            continue
        _subscription, created = subscribe_with_status(
            workspace, STARTER_SOURCE_KIND, {"url": source.url}, label=source.name
        )
        if created:
            added += 1
    return added


def _add_keywords(workspace, keywords) -> int:
    """Add the new enabled keywords to the general list as include terms."""
    general_list = ensure_general_list(workspace)
    known = {
        (normalize(term), mode) for term, mode in general_list.keywords.values_list("term", "mode")
    }
    added = 0
    for mode in Keyword.Mode.values:
        terms = [
            keyword.term
            for keyword in keywords
            if keyword.enabled
            and keyword.mode == mode
            and (normalize(keyword.term), mode) not in known
        ]
        if terms:
            result = add_keywords_from_text(
                general_list, "\n".join(terms), mode=mode, kind=Keyword.Kind.INCLUDE
            )
            added += result.saved
    return added
