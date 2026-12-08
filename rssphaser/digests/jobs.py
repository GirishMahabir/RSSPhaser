"""The scheduler's mail jobs. Only the lease holder runs them, and only while digests are on."""

from rssphaser.core.models import InstanceSettings
from rssphaser.digests import due, notify, outbox


def _mail_is_on(runner) -> bool:
    if not runner.holds_lease:
        return False
    instance = InstanceSettings.get()
    return instance.collections_enabled and instance.digests_enabled


def run_digests(runner) -> None:
    """Freeze or queue the digests that are due, and remind owners of forgotten drafts."""
    if not _mail_is_on(runner):
        return
    due.process_due()
    notify.send_reminders()


def run_outbox(runner) -> None:
    """Send the queued emails."""
    if not _mail_is_on(runner):
        return
    outbox.process()
