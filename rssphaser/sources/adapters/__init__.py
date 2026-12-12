"""The adapter registry: built-in source types plus third-party ones from entry points.

Adding a source type means writing its module and adding one ``register_adapter`` line at the
bottom of this file. Packages can also register through the ``rssphaser.source_adapters``
entry-point group; each entry point must load to an adapter instance.
"""

import logging
from importlib.metadata import entry_points

from rssphaser.core.models import InstanceSettings
from rssphaser.sources.adapters.base import SourceAdapter
from rssphaser.sources.adapters.cisa_kev import CisaKevAdapter
from rssphaser.sources.adapters.github_advisories import GitHubAdvisoriesAdapter
from rssphaser.sources.adapters.nvd import NvdAdapter
from rssphaser.sources.adapters.rss import RssAdapter

logger = logging.getLogger(__name__)

ENTRY_POINT_GROUP = "rssphaser.source_adapters"

_registry: dict[str, SourceAdapter] = {}
_entry_points_loaded = False


class UnknownAdapterError(Exception):
    """No adapter is registered for the requested kind."""


def register_adapter(adapter: SourceAdapter) -> None:
    """Make an adapter available under its ``kind``."""
    _registry[adapter.kind] = adapter


def all_adapters() -> dict[str, SourceAdapter]:
    """Every registered adapter, entry-point ones included (loaded on first use)."""
    _load_entry_points_once()
    return dict(_registry)


def enabled_adapters() -> dict[str, SourceAdapter]:
    """Adapters whose instance switch is on. Kinds without a switch are always enabled."""
    instance_settings = InstanceSettings.get()
    enabled = {}
    for kind, adapter in all_adapters().items():
        switch_is_on = getattr(instance_settings, f"adapter_{kind}_enabled", True)
        if switch_is_on:
            enabled[kind] = adapter
    return enabled


def instance_wide_kinds() -> set[str]:
    """Enabled kinds polled for the whole instance, even with no subscription."""
    return {
        kind for kind, adapter in enabled_adapters().items() if adapter.polled_without_subscription
    }


def switched_off_kinds() -> set[str]:
    """Installed kinds whose instance switch is off: their sources are not polled."""
    return set(all_adapters()) - set(enabled_adapters())


def get_adapter(kind: str) -> SourceAdapter:
    """The adapter for ``kind``, whether or not it is enabled."""
    try:
        return all_adapters()[kind]
    except KeyError:
        raise UnknownAdapterError(kind) from None


def _load_entry_points_once() -> None:
    global _entry_points_loaded
    if _entry_points_loaded:
        return
    _entry_points_loaded = True
    for entry_point in entry_points(group=ENTRY_POINT_GROUP):
        try:
            register_adapter(entry_point.load())
        except Exception:
            # A broken third-party package must not take the built-in source types down.
            logger.warning(
                "Skipping source adapter %r: it failed to load", entry_point.name, exc_info=True
            )


# Built-in adapters are registered here, one line each (added with the adapter itself).
register_adapter(RssAdapter())
register_adapter(GitHubAdvisoriesAdapter())
register_adapter(CisaKevAdapter())
register_adapter(NvdAdapter())
