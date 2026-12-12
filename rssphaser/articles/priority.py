"""Priority signals: the KEV and severity badges, and the article bonus built from them.

Keyword weights default to 1, so a KEV article (bonus 10) ranks above any ordinary match.
Identifiers arrive already normalized (see ``vulnerabilities.facts_for``).
"""

from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from rssphaser.articles.models import SEVERITIES, Article, VulnerabilityInfo
from rssphaser.articles.vulnerabilities import facts_for

KEV_BONUS = 10
SEVERITY_BONUS = {"critical": 5, "high": 3, "medium": 1, "low": 0}
REFRESH_WINDOW = timedelta(days=90)  # the inbox retention default
REFRESH_BATCH = 1000
SEVERITY_LABELS = {
    "critical": _("Critical"),
    "high": _("High"),
    "medium": _("Medium"),
    "low": _("Low"),
}


@dataclass(frozen=True)
class Signals:
    actively_exploited: bool = False
    ransomware: bool = False
    kev_added_on: date | None = None
    severity: str = ""

    @property
    def severity_label(self) -> str:
        """The translated name of the severity, empty when there is none."""
        return SEVERITY_LABELS.get(self.severity, "")

    @property
    def has_badges(self) -> bool:
        return self.actively_exploited or bool(self.severity)


def signals_for(identifiers: Iterable[str], facts: dict[str, VulnerabilityInfo]) -> Signals:
    """The badges for an article with these identifiers: KEV from any of them (earliest date),
    and the highest severity any of them has."""
    known = [facts[identifier] for identifier in identifiers if identifier in facts]
    kev_infos = [info for info in known if info.in_kev]
    return Signals(
        actively_exploited=bool(kev_infos),
        ransomware=any(info.kev_ransomware for info in kev_infos),
        kev_added_on=min((info.kev_added_on for info in kev_infos), default=None),
        severity=_highest_severity(info.severity for info in known),
    )


def _highest_severity(severities: Iterable[str]) -> str:
    ranks = [SEVERITIES.index(severity) for severity in severities if severity in SEVERITIES]
    if not ranks:
        return ""
    return SEVERITIES[max(ranks)]


def bonus_for(signals: Signals) -> int:
    bonus = SEVERITY_BONUS.get(signals.severity, 0)
    if signals.actively_exploited:
        bonus += KEV_BONUS
    return bonus


def bonuses_for[K: Hashable](identifier_lists: dict[K, list[str]]) -> dict[K, int]:
    """The bonus of each key, reading the facts of all identifiers in one go."""
    every_identifier = {
        identifier for identifiers in identifier_lists.values() for identifier in identifiers
    }
    facts = facts_for(every_identifier)
    return {
        key: bonus_for(signals_for(identifiers, facts))
        for key, identifiers in identifier_lists.items()
    }


def refresh_bonuses(*, now: datetime | None = None) -> int:
    """Recompute the bonus of recent articles and store the ones that changed. Returns how many
    changed. Facts move after an article is stored (a CVE joins KEV), hence the hourly sweep."""
    now = now or timezone.now()
    recent = Article.objects.filter(fetched_at__gte=now - REFRESH_WINDOW)
    changed = 0
    last_pk = 0
    while True:
        rows = list(
            recent.filter(pk__gt=last_pk)
            .order_by("pk")
            .values_list("pk", "identifiers", "signal_bonus")[:REFRESH_BATCH]
        )
        if not rows:
            return changed
        changed += _refresh_batch(rows)
        last_pk = rows[-1][0]


def _refresh_batch(rows: list[tuple[int, list[str], int]]) -> int:
    bonuses = bonuses_for({pk: identifiers for pk, identifiers, _bonus in rows})
    stale = [
        Article(pk=pk, signal_bonus=bonuses[pk]) for pk, _ids, bonus in rows if bonuses[pk] != bonus
    ]
    Article.objects.bulk_update(stale, ["signal_bonus"])
    return len(stale)
