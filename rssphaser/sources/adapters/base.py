"""The interface every source type implements, and the data it exchanges with the poller."""

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

from django import forms

from rssphaser.core.hashing import sha256_hex
from rssphaser.sources.http import SafeHttpClient

if TYPE_CHECKING:
    from rssphaser.sources.models import Source


@dataclass
class NormalizedItem:
    """One entry from a source, in the shape every adapter produces."""

    dedup_id: str
    title: str
    link: str
    html: str
    text: str
    author: str = ""
    published: datetime | None = None
    identifiers: tuple[str, ...] = ()
    extra: dict = field(default_factory=dict)


@dataclass
class FetchResult:
    """The outcome of one fetch: "ok", "not_modified" or "error", plus new state to remember."""

    status: str
    items: list[NormalizedItem] = field(default_factory=list)
    state: dict = field(default_factory=dict)
    error: str = ""
    retry_after_seconds: int | None = None
    skipped_items: int = 0  # entries the adapter could not read and left out


class SourceAdapter(ABC):
    """A source type. Register one instance with ``register_adapter``."""

    kind: str
    label: str
    minimum_interval_minutes: int
    # A valid configuration for ``manage.py check_adapters``; None skips the adapter there.
    sample_config: dict | None = None
    # Whether the new-source page can look for feeds on a web page typed in its config form.
    supports_discovery: bool = False

    @abstractmethod
    def config_form_class(self) -> type[forms.Form]:
        """The form members fill in to add a source of this type."""

    @abstractmethod
    def canonical_config(self, raw: dict) -> dict:
        """Validate raw input and return the normalized config. Raises ValidationError."""

    @abstractmethod
    def display_url(self, config: dict) -> str:
        """An address safe to show: no credentials, no query string."""

    @abstractmethod
    def fetch(self, source: "Source", http: SafeHttpClient) -> FetchResult:
        """Fetch the source once. Network failures belong in the result, not in exceptions."""


def fetch_key(kind: str, canonical: dict) -> str:
    """The identity of a source: two subscriptions with the same key share one Source row."""
    canonical_json = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return sha256_hex(f"{kind}\n{canonical_json}")
