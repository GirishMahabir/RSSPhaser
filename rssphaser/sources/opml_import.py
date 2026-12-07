"""Subscribing a workspace to the feeds of an imported OPML file."""

from dataclasses import dataclass

from django.core.exceptions import ValidationError

from rssphaser.core.quotas import QuotaExceeded
from rssphaser.sources.adapters import get_adapter
from rssphaser.sources.adapters.rss import RSS_KIND
from rssphaser.sources.models import Subscription
from rssphaser.sources.services import subscribe_with_status

MAX_IMPORTED_OUTLINES = 500
LABEL_MAX_LENGTH = Subscription._meta.get_field("label").max_length


@dataclass(frozen=True)
class ImportResult:
    created: int = 0
    existing: int = 0
    invalid: int = 0
    ignored: int = 0  # feeds beyond the limit, not read
    skipped_for_quota: int = 0  # read, but the workspace's subscription limit was reached

    @property
    def read(self) -> int:
        """How many feeds of the file were read."""
        return self.created + self.existing + self.invalid + self.skipped_for_quota


def import_feeds(workspace, feeds: list[tuple[str, str]]) -> ImportResult:
    """Subscribe to each (title, address) as an RSS source; bad addresses are counted, not fatal.

    Raises AdapterDisabledError when the instance has switched RSS sources off.
    """
    created = existing = invalid = skipped_for_quota = 0
    to_read = feeds[:MAX_IMPORTED_OUTLINES]
    for position, (title, address) in enumerate(to_read):
        config = _valid_config(address)
        if config is None:
            invalid += 1
            continue
        try:
            _subscription, is_new = subscribe_with_status(
                workspace, RSS_KIND, config, label=title[:LABEL_MAX_LENGTH]
            )
        except QuotaExceeded:
            skipped_for_quota = len(to_read) - position  # this feed and all that follow
            break
        except ValidationError:  # an address with a user name or password, for one
            invalid += 1
            continue
        if is_new:
            created += 1
        else:
            existing += 1
    ignored = max(len(feeds) - MAX_IMPORTED_OUTLINES, 0)
    return ImportResult(created, existing, invalid, ignored, skipped_for_quota)


def _valid_config(address: str) -> dict | None:
    """The adapter form's cleaned data for the address, or None when the form refuses it."""
    form = get_adapter(RSS_KIND).config_form_class()({"url": address})
    if not form.is_valid():
        return None
    return form.cleaned_data
