"""Checks the source adapters: their sample configuration, and with --live the real service."""

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from rssphaser.core.env import Env
from rssphaser.sources.adapters import all_adapters, enabled_adapters
from rssphaser.sources.http import SafeHttpClient
from rssphaser.sources.models import Source


class AdapterCheckError(Exception):
    """One adapter failed its check; the message says why."""


class Command(BaseCommand):
    help = "Validate each enabled source adapter's sample configuration; --live also fetches it."

    def add_arguments(self, parser):
        parser.add_argument("--live", action="store_true", help="fetch from the real service")

    def handle(self, *args, live, **options):
        failures = 0
        for kind, adapter in adapters_to_check().items():
            try:
                message = check_live(adapter) if live else check_config(adapter)
            except AdapterCheckError as error:
                failures += 1
                self.stderr.write(f"{kind}: FAILED - {error}")
            else:
                self.stdout.write(f"{kind}: {message}")
        if failures:
            raise CommandError(f"{failures} adapter check(s) failed")


def adapters_to_check() -> dict:
    """Enabled adapters, plus any whose ADAPTER_<KIND>_LIVE variable is on (a fresh CI database)."""
    adapters = enabled_adapters()
    for kind, adapter in all_adapters().items():
        if Env().bool(f"ADAPTER_{kind.upper()}_LIVE", False):
            adapters[kind] = adapter
    return adapters


def check_config(adapter) -> str:
    """Validate the adapter's sample configuration."""
    sample_config(adapter)
    return "sample configuration is valid"


# Adapters that must return items for their sample window: an empty answer means a wrong field.
ITEMS_REQUIRED_KINDS = ("nvd",)


def check_live(adapter) -> str:
    """Fetch the sample source once, through the safe HTTP client."""
    source = Source(kind=adapter.kind, config=sample_config(adapter))
    result = adapter.fetch(source, SafeHttpClient())
    if result.status == "error":
        raise AdapterCheckError(result.error)
    require_readable(adapter.kind, result)
    return live_summary(result)


def require_readable(kind: str, result) -> None:
    """Fail on anything that means the adapter misreads the real service."""
    if result.skipped_items > 0:
        raise AdapterCheckError(f"{result.skipped_items} record(s) skipped as unreadable")
    if result.kev_catalog is not None and not result.kev_catalog:
        raise AdapterCheckError("the KEV catalog yielded no KEV entries")
    if kind in ITEMS_REQUIRED_KINDS and not result.items:
        raise AdapterCheckError("no items for the sample window")


def live_summary(result) -> str:
    kev_count = len(result.kev_catalog or [])
    summary = f"{len(result.items)} items, {kev_count} KEV entries, "
    summary += f"{len(result.severity_facts)} severities"
    if not result.items:
        return f"{summary}, warning: no items in the window"
    return f"{summary}, first: {result.items[0].title}"


def sample_config(adapter) -> dict:
    """The adapter's sample configuration in canonical form."""
    if adapter.sample_config is None:
        raise AdapterCheckError("the adapter declares no sample configuration")
    try:
        return adapter.canonical_config(adapter.sample_config)
    except ValidationError as error:
        raise AdapterCheckError("; ".join(error.messages)) from error
