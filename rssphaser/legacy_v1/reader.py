"""Reads a restored v1 database into plain rows, so the importer never touches v1 models."""

from dataclasses import dataclass
from datetime import UTC, datetime

from .models import V1AppState, V1Keyword, V1Match, V1Source


@dataclass(frozen=True)
class V1SourceRow:
    id: int
    name: str
    url: str
    enabled: bool
    created_at: datetime


@dataclass(frozen=True)
class V1KeywordRow:
    id: int
    term: str
    mode: str
    enabled: bool


@dataclass(frozen=True)
class V1MatchRow:
    id: int
    source_id: int
    source_name: str
    dedup_id: str
    title: str
    link: str
    body: str
    author: str
    published_at: datetime | None
    fetched_at: datetime


@dataclass(frozen=True)
class V1Snapshot:
    sources: tuple[V1SourceRow, ...]
    keywords: tuple[V1KeywordRow, ...]
    matches: tuple[V1MatchRow, ...]
    settings: dict[str, str]


def as_utc(value: datetime | None) -> datetime | None:
    """v1 stored naive UTC; a naive value is UTC, never server-local time."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _source_row(source: V1Source) -> V1SourceRow:
    return V1SourceRow(
        id=source.id,
        name=source.name,
        url=source.url,
        enabled=source.enabled,
        created_at=as_utc(source.created_at),
    )


def _keyword_row(keyword: V1Keyword) -> V1KeywordRow:
    return V1KeywordRow(
        id=keyword.id, term=keyword.term, mode=keyword.mode, enabled=keyword.enabled
    )


def _match_row(match: V1Match) -> V1MatchRow:
    return V1MatchRow(
        id=match.id,
        source_id=match.source_id,
        source_name=match.source_name or "",
        dedup_id=match.dedup_id,
        title=match.title,
        link=match.link,
        body=match.body or "",
        author=match.author or "",
        published_at=as_utc(match.published_at),
        fetched_at=as_utc(match.fetched_at),
    )


def read_snapshot(using: str = "v1") -> V1Snapshot:
    """Everything the importer needs from v1, ordered by integer id (never by text)."""
    return V1Snapshot(
        sources=tuple(_source_row(s) for s in V1Source.objects.using(using).order_by("id")),
        keywords=tuple(_keyword_row(k) for k in V1Keyword.objects.using(using).order_by("id")),
        matches=tuple(_match_row(m) for m in V1Match.objects.using(using).order_by("id")),
        settings={s.key: s.value for s in V1AppState.objects.using(using)},
    )
