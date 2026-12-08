from datetime import UTC, datetime, timedelta, timezone

import pytest

from rssphaser.legacy_v1.models import V1Source
from rssphaser.legacy_v1.reader import as_utc, read_snapshot
from rssphaser.legacy_v1.router import V1Router, V1WriteRefused

# transaction=True: SQLite cannot create tables for the v1 models inside the per-test transaction.
pytestmark = pytest.mark.django_db(databases={"default", "v1"}, transaction=True)


def test_snapshot_reads_every_table(v1_rows):
    snapshot = read_snapshot()

    assert [(s.id, s.name, s.url, s.enabled) for s in snapshot.sources] == [
        (1, "Alpha", "https://a.example/feed", True),
        (2, "Beta", "https://b.example/feed", False),
    ]
    assert [(k.id, k.term, k.mode, k.enabled) for k in snapshot.keywords] == [
        (1, "ransomware", "word", True),
        (2, "CVE-", "contains", False),
    ]
    assert [m.id for m in snapshot.matches] == [1, 2, 3]
    first = snapshot.matches[0]
    assert (first.source_id, first.source_name, first.dedup_id) == (1, "Alpha", "a")
    assert (first.title, first.link, first.body, first.author) == (
        "First",
        "https://a.example/1",
        "Body",
        "Ann",
    )
    assert snapshot.settings == {"poll_interval_minutes": "15", "initialized": "1"}


def test_missing_text_becomes_empty_string(v1_rows):
    third = read_snapshot().matches[2]

    assert (third.body, third.author, third.source_name) == ("", "", "")
    assert third.published_at is None


def test_naive_times_become_utc(v1_rows, settings):
    # With USE_TZ off the backend hands back naive datetimes, as a v1 dump read without Django's
    # time zone support would; the reader must still call them UTC.
    settings.USE_TZ = False

    snapshot = read_snapshot()

    assert snapshot.sources[0].created_at == datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    assert snapshot.matches[0].published_at == datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    assert snapshot.matches[0].fetched_at.utcoffset() == timedelta(0)


def test_as_utc_reads_a_naive_value_as_utc_and_converts_an_aware_one():
    assert as_utc(datetime(2026, 3, 1, 10, 0)) == datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    plus_two = datetime(2026, 3, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))
    assert as_utc(plus_two) == datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    assert as_utc(None) is None


def test_empty_database_gives_an_empty_snapshot(v1_tables):
    snapshot = read_snapshot()

    assert (snapshot.sources, snapshot.keywords, snapshot.matches) == ((), (), ())
    assert snapshot.settings == {}


def test_router_never_migrates_or_writes_v1(v1_tables):
    router = V1Router()

    assert router.allow_migrate("default", "legacy_v1", "v1source") is False
    assert router.allow_migrate("v1", "legacy_v1", "v1source") is False
    assert router.allow_migrate("v1", "sources", "source") is False
    assert router.allow_migrate("default", "sources", "source") is None
    with pytest.raises(V1WriteRefused):
        V1Source(name="x", url="https://x.example", created_at=datetime.now(UTC)).save()


def test_router_reads_v1_models_from_v1_only():
    router = V1Router()

    assert router.db_for_read(V1Source) == "v1"
    from rssphaser.sources.models import Source

    assert router.db_for_read(Source) is None
    assert router.db_for_write(Source) is None
