"""Per-workspace and per-user limits, set on the instance settings (0 means unlimited).

Callers count what exists with one query and pass it as ``used``. A single creation calls
``check_room``; a bulk operation asks ``room_left`` once and adds that many at most.
"""

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from rssphaser.core.models import InstanceSettings

# For each kind: the instance setting holding its limit, and the refusal naming that limit.
LIMIT_FIELDS = {
    "subscriptions": "quota_subscriptions_per_workspace",
    "wordlists": "quota_wordlists_per_workspace",
    "terms": "quota_terms_per_list",
    "feed_links": "quota_feed_links_per_user",
    "collections": "quota_collections_per_workspace",
    "auto_save_rules": "quota_auto_save_rules_per_workspace",
    "contacts": "quota_contacts_per_workspace",
    "digests": "quota_digests_per_workspace",
    "recipients": "quota_recipients_per_digest",
    "digest_emails": "quota_digest_emails_per_day",
}
MESSAGES = {
    "subscriptions": _("A workspace is limited to %(limit)d subscriptions."),
    "wordlists": _("A workspace is limited to %(limit)d wordlists."),
    "terms": _("A wordlist is limited to %(limit)d terms."),
    "feed_links": _("An account is limited to %(limit)d feed links."),
    "collections": _("A workspace is limited to %(limit)d collections."),
    "auto_save_rules": _("A workspace is limited to %(limit)d auto-save rules."),
    "contacts": _("A workspace is limited to %(limit)d contacts."),
    "digests": _("A workspace is limited to %(limit)d digests."),
    "recipients": _("A digest is limited to %(limit)d recipients."),
    "digest_emails": _("A workspace is limited to %(limit)d digest emails a day."),
}


class QuotaExceeded(ValidationError):
    """A limit is reached; the message names it and is fit to show to the user."""

    def __init__(self, kind: str, limit: int):
        super().__init__(MESSAGES[kind], code="quota_exceeded", params={"limit": limit})
        self.kind = kind


def _limit(kind: str) -> int:
    return getattr(InstanceSettings.get(), LIMIT_FIELDS[kind])


def _room(limit: int, used: int) -> int | None:
    if limit == 0:
        return None
    return max(limit - used, 0)


def room_left(kind: str, used: int) -> int | None:
    """How many more may be added given ``used`` existing ones; None when unlimited."""
    return _room(_limit(kind), used)


def check_room(kind: str, *, used: int, adding: int = 1) -> None:
    """Raise QuotaExceeded unless ``adding`` more fit beside the ``used`` ones."""
    limit = _limit(kind)
    room = _room(limit, used)
    if room is not None and adding > room:
        raise QuotaExceeded(kind, limit)


def skipped_for_quota_text(count: int) -> str:
    """The sentence every bulk operation (OPML import, starter pack, pasted terms) adds when
    some of its entries were left out because a limit was reached."""
    return ngettext(
        "%(count)d item skipped because a limit was reached.",
        "%(count)d items skipped because a limit was reached.",
        count,
    ) % {"count": count}
