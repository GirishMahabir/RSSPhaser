from datetime import UTC, datetime, time
from types import SimpleNamespace

from rssphaser.digests.schedule import Schedule, describe, next_run_after, period_label


def make(kind="daily", send_time=time(8, 0), weekday=0, day_of_month=1, time_zone="UTC"):
    return Schedule(kind, send_time, weekday, day_of_month, time_zone)


def utc(*args):
    return datetime(*args, tzinfo=UTC)


def test_of_reads_the_digest_fields():
    digest = SimpleNamespace(
        schedule="weekly", send_time=time(9, 15), weekday=3, day_of_month=7, time_zone="Asia/Tokyo"
    )
    assert Schedule.of(digest) == make("weekly", time(9, 15), 3, 7, "Asia/Tokyo")


def test_daily_next_run_is_later_today_or_tomorrow():
    schedule = make()
    assert next_run_after(schedule, utc(2026, 12, 8, 7, 0)) == utc(2026, 12, 8, 8, 0)
    assert next_run_after(schedule, utc(2026, 12, 8, 9, 0)) == utc(2026, 12, 9, 8, 0)


def test_strictly_after_skips_an_exact_occurrence():
    assert next_run_after(make(), utc(2026, 12, 8, 8, 0)) == utc(2026, 12, 9, 8, 0)


def test_daily_keeps_local_time_across_dst():
    schedule = make(time_zone="Europe/Paris")
    # Spring forward on 29 March 2026: 08:00 local is 07:00 UTC, then 06:00 UTC.
    assert next_run_after(schedule, utc(2026, 3, 28, 7, 0)) == utc(2026, 3, 29, 6, 0)
    assert next_run_after(schedule, utc(2026, 3, 28, 6, 0)) == utc(2026, 3, 28, 7, 0)
    # Fall back on 25 October 2026: 06:00 UTC, then 07:00 UTC.
    assert next_run_after(schedule, utc(2026, 10, 24, 6, 0)) == utc(2026, 10, 25, 7, 0)
    assert next_run_after(schedule, utc(2026, 10, 25, 7, 0)) == utc(2026, 10, 26, 7, 0)


def test_nonexistent_local_time_moves_forward():
    schedule = make(send_time=time(2, 30), time_zone="Europe/Paris")
    # 02:30 does not exist on 29 March 2026; 03:00 local (01:00 UTC) is the first valid minute.
    assert next_run_after(schedule, utc(2026, 3, 28, 12, 0)) == utc(2026, 3, 29, 1, 0)


def test_ambiguous_local_time_takes_the_first_occurrence():
    schedule = make(send_time=time(2, 30), time_zone="Europe/Paris")
    # 02:30 happens twice on 25 October 2026; the first is still summer time (00:30 UTC).
    assert next_run_after(schedule, utc(2026, 10, 24, 12, 0)) == utc(2026, 10, 25, 0, 30)


def test_weekly_picks_the_next_weekday():
    schedule = make("weekly", weekday=0)
    # 8 December 2026 is a Tuesday; the next Monday is the 14th.
    assert next_run_after(schedule, utc(2026, 12, 8, 12, 0)) == utc(2026, 12, 14, 8, 0)
    # On the Monday itself, before the send time, it is the same day.
    assert next_run_after(schedule, utc(2026, 12, 14, 7, 0)) == utc(2026, 12, 14, 8, 0)
    assert next_run_after(schedule, utc(2026, 12, 14, 8, 0)) == utc(2026, 12, 21, 8, 0)


def test_monthly_day_31_clamps_to_month_end():
    schedule = make("monthly", day_of_month=31)
    assert next_run_after(schedule, utc(2027, 2, 1, 0, 0)) == utc(2027, 2, 28, 8, 0)
    assert next_run_after(schedule, utc(2027, 4, 1, 0, 0)) == utc(2027, 4, 30, 8, 0)
    assert next_run_after(schedule, utc(2027, 1, 31, 8, 0)) == utc(2027, 2, 28, 8, 0)


def test_monthly_rolls_over_the_year():
    schedule = make("monthly", day_of_month=15)
    assert next_run_after(schedule, utc(2026, 12, 15, 9, 0)) == utc(2027, 1, 15, 8, 0)


def test_result_is_utc_for_a_zone_ahead_of_utc():
    schedule = make(time_zone="Asia/Tokyo")
    # 08:00 in Tokyo is 23:00 UTC the evening before.
    assert next_run_after(schedule, utc(2026, 12, 8, 12, 0)) == utc(2026, 12, 8, 23, 0)


def test_manual_has_no_next_run():
    assert next_run_after(make("manual"), utc(2026, 12, 8, 12, 0)) is None


def test_describe_and_period_label():
    assert describe(make(time_zone="Europe/Paris")) == "Every day at 08:00 (Europe/Paris)"
    assert describe(make("weekly", weekday=0)) == "Every Monday at 08:00 (UTC)"
    assert describe(make("monthly", day_of_month=31)) == (
        "On day 31 of each month (or its last day) at 08:00 (UTC)"
    )
    assert describe(make("manual")) == "Only when sent by hand"

    assert period_label(utc(2026, 11, 30, 8), utc(2026, 12, 6, 8), "UTC") == "30 Nov – 6 Dec 2026"
    assert period_label(utc(2026, 12, 1, 8), utc(2026, 12, 6, 8), "UTC") == "1 Dec – 6 Dec 2026"
    assert (
        period_label(utc(2026, 12, 28, 8), utc(2027, 1, 3, 8), "UTC") == "28 Dec 2026 – 3 Jan 2027"
    )
    assert period_label(None, utc(2026, 12, 6, 8), "UTC") == "until 6 Dec 2026"


def test_period_label_uses_the_time_zone():
    # 23:00 UTC on the 6th is already the 7th in Tokyo.
    assert period_label(None, utc(2026, 12, 6, 23, 0), "Asia/Tokyo") == "until 7 Dec 2026"


def test_period_label_names_the_months_in_the_active_language():
    from django.utils import translation

    with translation.override("fr"):
        label = period_label(utc(2026, 12, 1, 8), utc(2026, 12, 8, 8), "UTC")

    assert "Déc" in label
    assert "Dec" not in label
