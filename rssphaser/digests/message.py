"""The one place a digest becomes an email: subject, text, HTML and headers.

The live preview, the test send and the outbox all call ``build``, so what a person previews
is what a recipient receives.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from email.utils import formataddr
from zoneinfo import ZoneInfo

from django.conf import settings
from django.template.loader import render_to_string
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import get_language

from rssphaser.accounts.branding import logo_url
from rssphaser.core import mail
from rssphaser.digests import runs
from rssphaser.digests.models import Digest
from rssphaser.digests.schedule import DAY_YEAR_FORMAT, period_label
from rssphaser.sources.content import safe_link

PLACEHOLDER = re.compile(r"\{(contact_name|period|count)\}")


@dataclass(frozen=True)
class Message:
    subject: str
    text: str
    html: str
    from_email: str
    reply_to: list[str]
    headers: dict[str, str]


def preview_items(digest: Digest, now: datetime):
    """The items the next run would hold if it were frozen at `now`."""
    return runs.snapshot_items(digest, digest.cursor, now).items


def preview_period(digest: Digest, now: datetime) -> str:
    return period_label(digest.cursor, now, digest.time_zone)


def run_period(run) -> str:
    """The period a run covers, as the email and the review page name it."""
    return period_label(run.window_start, run.window_end, run.digest.time_zone)


def fill_placeholders(text: str, values: dict[str, str]) -> str:
    """Replace the three known placeholders in one pass. Any other brace stays as typed, and a
    value that looks like a placeholder is not replaced again."""
    return PLACEHOLDER.sub(lambda found: values[found.group(1)], text)


def build(
    digest: Digest,
    items,
    *,
    intro: str,
    subject: str,
    recipient_name: str,
    unsubscribe_url: str | None,
    period: str,
) -> Message:
    included = [item for item in items if item.included]
    values = {
        "contact_name": recipient_name,
        "period": period,
        "count": str(len(included)),
    }
    subject = mail.one_line(fill_placeholders(subject, values))
    context = _context(digest, included, fill_placeholders(intro, values), subject)
    context["unsubscribe_url"] = unsubscribe_url
    return Message(
        subject=subject,
        text=render_to_string("digests/email/digest.txt", context),
        html=render_to_string("digests/email/digest.html", context),
        from_email=from_address(digest),
        reply_to=reply_to_addresses(digest),
        headers=unsubscribe_headers(unsubscribe_url),
    )


def from_address(digest: Digest) -> str:
    name = f"{digest.workspace.display_brand} via RSSPhaser"
    return formataddr((mail.one_line(name), settings.DEFAULT_FROM_EMAIL))


def reply_to_addresses(digest: Digest) -> list[str]:
    user = digest.reply_to
    if user is None or not user.is_active or not user.email:
        return []
    return [user.email]


def unsubscribe_headers(url: str | None) -> dict[str, str]:
    if not url:
        return {}
    return {
        "List-Unsubscribe": f"<{url}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }


def _context(digest: Digest, items, intro: str, subject: str) -> dict:
    workspace = digest.workspace
    return {
        "language": get_language(),
        "subject": subject,
        "intro": intro,
        "groups": _groups(digest, items),
        "brand": workspace.display_brand,
        "accent_color": workspace.accent_color,
        "logo_url": logo_url(workspace),
        "footer": workspace.email_footer,
    }


def _groups(digest: Digest, items) -> list[dict]:
    """Items by collection, in the order of their positions (a group sits where its first item
    does). Each item gets the line under its title and only a safe link."""
    groups: dict[str, list] = {}
    for item in sorted(items, key=lambda item: item.position):
        groups.setdefault(item.collection_name, []).append(_shown(digest, item))
    return [{"name": name, "items": shown} for name, shown in groups.items()]


def _shown(digest: Digest, item) -> dict:
    return {
        "title": item.title,
        "link": safe_link(item.link),
        "details": _details(digest, item),
        "client_note": item.client_note,
        "summary": item.summary if digest.include_summaries else "",
    }


def _details(digest: Digest, item) -> str:
    """The source and the date, as in "Example News · 6 Dec 2026"."""
    parts = []
    if item.source_label:
        parts.append(item.source_label)
    if item.published_at:
        local = timezone.localtime(item.published_at, ZoneInfo(digest.time_zone))
        parts.append(date_format(local, DAY_YEAR_FORMAT))
    return " · ".join(parts)


def send_message(msg: Message, *, to: str) -> bool:
    """Send through the digests mailer, without the application's subject prefix."""
    return mail.send(
        msg.subject,
        msg.text,
        to=[to],
        html=msg.html,
        mailer="digests",
        from_email=msg.from_email,
        reply_to=msg.reply_to,
        headers=msg.headers,
        prefix=False,
    )
