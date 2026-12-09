"""When a digest is next due, and how to say so. Pure date arithmetic: no database.

A digest's schedule is read in its own time zone; every result is UTC.
"""

import calendar
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils.formats import date_format
from django.utils.translation import gettext as _

from rssphaser.digests.models import Digest

Kind = Digest.Schedule

# How a day is written in an email and on the pages: translated, and the same everywhere.
DAY_FORMAT = "j M"
DAY_YEAR_FORMAT = "j M Y"

# The longest gap between two occurrences is a month, so this always finds one.
SEARCH_DAYS = 62


@dataclass(frozen=True)
class Schedule:
    kind: str
    send_time: time
    weekday: int  # Monday is 0.
    day_of_month: int
    time_zone: str

    @classmethod
    def of(cls, digest):
        return cls(
            kind=digest.schedule,
            send_time=digest.send_time,
            weekday=digest.weekday,
            day_of_month=digest.day_of_month,
            time_zone=digest.time_zone,
        )


def next_run_after(schedule: Schedule, after: datetime) -> datetime | None:
    """The first occurrence strictly after `after`, in UTC; None for a manual digest."""
    if schedule.kind == Kind.MANUAL:
        return None
    zone = ZoneInfo(schedule.time_zone)
    first_day = after.astimezone(zone).date()
    for offset in range(SEARCH_DAYS):
        day = first_day + timedelta(days=offset)
        if not _is_due_on(schedule, day):
            continue
        run = _local_to_utc(day, schedule.send_time, zone)
        if run > after:
            return run
    raise ValueError(f"No run found for {schedule!r}")  # Unreachable for valid schedules.


def _is_due_on(schedule: Schedule, day: date) -> bool:
    if schedule.kind == Kind.DAILY:
        return True
    if schedule.kind == Kind.WEEKLY:
        return day.weekday() == schedule.weekday
    if schedule.kind == Kind.MONTHLY:
        return day.day == _clamped_day(schedule.day_of_month, day)
    raise ValueError(f"Unknown schedule kind {schedule.kind!r}")


def _clamped_day(day_of_month: int, in_month: date) -> int:
    """A day 31 in a 30-day month means the last day."""
    last_day = calendar.monthrange(in_month.year, in_month.month)[1]
    return min(day_of_month, last_day)


def _local_to_utc(day: date, at: time, zone: ZoneInfo) -> datetime:
    local = datetime.combine(day, at)  # fold=0: an ambiguous time takes its first occurrence.
    while not _exists(local, zone):
        local += timedelta(minutes=1)  # Spring forward: first valid minute after the gap.
    return local.replace(tzinfo=zone).astimezone(UTC)


def _exists(local: datetime, zone: ZoneInfo) -> bool:
    """A local time that survives a round trip through UTC is a real one."""
    aware = local.replace(tzinfo=zone)
    round_trip = aware.astimezone(UTC).astimezone(zone)
    return round_trip.replace(tzinfo=None) == local


def describe(schedule: Schedule) -> str:
    if schedule.kind == Kind.MANUAL:
        return _("Only when sent by hand")
    values = {
        "time": schedule.send_time.strftime("%H:%M"),
        "time_zone": schedule.time_zone,
        "weekday": weekday_name(schedule.weekday),
        "day": schedule.day_of_month,
    }
    if schedule.kind == Kind.DAILY:
        return _("Every day at %(time)s (%(time_zone)s)") % values
    if schedule.kind == Kind.WEEKLY:
        return _("Every %(weekday)s at %(time)s (%(time_zone)s)") % values
    return _("On day %(day)s of each month (or its last day) at %(time)s (%(time_zone)s)") % values


def weekday_name(weekday: int) -> str:
    names = (
        _("Monday"),
        _("Tuesday"),
        _("Wednesday"),
        _("Thursday"),
        _("Friday"),
        _("Saturday"),
        _("Sunday"),
    )
    return names[weekday]


def period_label(start: datetime | None, end: datetime, time_zone: str) -> str:
    """For example "30 Nov – 6 Dec 2026"; without a start, "until 6 Dec 2026"."""
    zone = ZoneInfo(time_zone)
    end_day = end.astimezone(zone).date()
    if start is None:
        return _("until %(date)s") % {"date": _day_label(end_day, with_year=True)}
    start_day = start.astimezone(zone).date()
    same_year = start_day.year == end_day.year
    first = _day_label(start_day, with_year=not same_year)
    return f"{first} – {_day_label(end_day, with_year=True)}"


def _day_label(day: date, with_year: bool) -> str:
    return date_format(day, DAY_YEAR_FORMAT if with_year else DAY_FORMAT)
