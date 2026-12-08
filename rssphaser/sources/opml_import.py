"""Subscribing a workspace to the feeds of an imported OPML file."""

from dataclasses import dataclass

from rssphaser.sources.adapters import get_adapter
from rssphaser.sources.adapters.rss import RSS_KIND
from rssphaser.sources.models import Subscription
from rssphaser.sources.services import subscribe_each

MAX_IMPORTED_OUTLINES = 500
LABEL_MAX_LENGTH = Subscription._meta.get_field("label").max_length


@dataclass(frozen=True)
class ImportResult:
    created: int = 0
    existing: int = 0
    invalid: int = 0
    ignored: int = 0  # feeds beyond the limit, not read
    skipped_for_quota: int = 0  # read, but new subscriptions were refused: the limit was reached

    @property
    def read(self) -> int:
        """How many feeds of the file were read."""
        return self.created + self.existing + self.invalid + self.skipped_for_quota


def import_feeds(workspace, feeds: list[tuple[str, str]]) -> ImportResult:
    """Subscribe to each (title, address) as an RSS source; bad addresses are counted, not fatal.

    Raises AdapterDisabledError when the instance has switched RSS sources off.
    """
    entries = []
    not_addresses = 0
    for title, address in feeds[:MAX_IMPORTED_OUTLINES]:
        config = _valid_config(address)
        if config is None:
            not_addresses += 1
        else:
            entries.append((config, title[:LABEL_MAX_LENGTH]))
    outcome = subscribe_each(workspace, RSS_KIND, entries)
    return ImportResult(
        created=outcome.created,
        existing=outcome.existing,
        invalid=outcome.invalid + not_addresses,
        ignored=max(len(feeds) - MAX_IMPORTED_OUTLINES, 0),
        skipped_for_quota=outcome.skipped_for_quota,
    )


def _valid_config(address: str) -> dict | None:
    """The adapter form's cleaned data for the address, or None when the form refuses it."""
    form = get_adapter(RSS_KIND).config_form_class()({"url": address})
    if not form.is_valid():
        return None
    return form.cleaned_data
