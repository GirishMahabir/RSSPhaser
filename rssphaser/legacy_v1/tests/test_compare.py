import json
from datetime import UTC, datetime, timedelta
from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from rssphaser.accounts.models import User, Workspace, WorkspaceMember
from rssphaser.accounts.services import ensure_personal_workspace
from rssphaser.articles.models import Article, InboxItem
from rssphaser.core.models import InstanceSettings
from rssphaser.filtering.models import KeywordList
from rssphaser.legacy_v1.compare import Comparison, compare
from rssphaser.legacy_v1.management.commands.compare_v1 import parse_moment
from rssphaser.legacy_v1.reader import V1MatchRow, V1Snapshot
from rssphaser.sources.models import Source

SINCE = datetime(2026, 3, 1, tzinfo=UTC)
UNTIL = datetime(2026, 3, 2, tzinfo=UTC)
NOON = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
EDGE_MINUTES = 15


def make_source(key):
    return Source.objects.create(kind="rss", config={}, fetch_key=key)


@pytest.fixture
def owner(db):
    return User.objects.create_user("maria")


@pytest.fixture
def source(db):
    return make_source("a")


def v1_snapshot(**fetched_at_by_id):
    matches = tuple(
        V1MatchRow(
            id=number,
            source_id=1,
            source_name="Alpha",
            dedup_id=dedup_id,
            title=dedup_id,
            link="",
            body="",
            author="",
            published_at=None,
            fetched_at=fetched_at,
        )
        for number, (dedup_id, fetched_at) in enumerate(fetched_at_by_id.items(), start=1)
    )
    return V1Snapshot(sources=(), keywords=(), matches=matches, settings={})


def add_v2_item(owner, source, dedup_id, matched_at):
    article = Article.objects.create(
        source=source, dedup_id=dedup_id, title=dedup_id, content_hash="x"
    )
    InboxItem.objects.create(
        workspace=ensure_personal_workspace(owner), article=article, matched_at=matched_at
    )


def run_compare(snapshot, owner):
    return compare(snapshot, owner, since=SINCE, until=UNTIL, edge_minutes=EDGE_MINUTES)


def test_identical_sets_match(owner, source):
    for dedup_id in ("a", "b"):
        add_v2_item(owner, source, dedup_id, NOON)

    result = run_compare(v1_snapshot(a=NOON, b=NOON), owner)

    assert result == Comparison(
        window_start=SINCE,
        window_end=UNTIL,
        only_in_v1=(),
        only_in_v2=(),
        near_edges=(),
        matched=2,
    )


def test_differences_listed_per_side(owner, source):
    add_v2_item(owner, source, "shared", NOON)
    add_v2_item(owner, source, "z-v2", NOON)
    add_v2_item(owner, source, "a-v2", NOON)

    result = run_compare(v1_snapshot(shared=NOON, only=NOON, also=NOON), owner)

    assert result.matched == 1
    assert result.only_in_v1 == ("also", "only")
    assert result.only_in_v2 == ("a-v2", "z-v2")
    assert result.near_edges == ()


def test_items_outside_the_window_and_other_workspaces_are_ignored(owner, source):
    stranger = User.objects.create_user("stranger")
    add_v2_item(owner, source, "before", SINCE - timedelta(hours=1))
    add_v2_item(owner, source, "at-until", UNTIL)
    add_v2_item(stranger, source, "theirs", NOON)

    result = run_compare(v1_snapshot(before=SINCE - timedelta(hours=1), late=UNTIL), owner)

    assert result.matched == 0
    assert result.only_in_v1 == ()
    assert result.only_in_v2 == ()


def test_same_id_under_two_sources_counts_once(owner, source):
    other = make_source("b")
    add_v2_item(owner, source, "dup", NOON)
    add_v2_item(owner, other, "dup", NOON)

    result = run_compare(v1_snapshot(dup=NOON), owner)

    assert result.matched == 1
    assert result.only_in_v2 == ()


def test_compare_writes_nothing(owner):
    Workspace.objects.filter(personal_owner=owner).delete()
    before = (
        Workspace.objects.count(),
        WorkspaceMember.objects.count(),
        KeywordList.objects.count(),
    )

    result = run_compare(v1_snapshot(a=NOON), owner)

    after = (
        Workspace.objects.count(),
        WorkspaceMember.objects.count(),
        KeywordList.objects.count(),
    )
    assert after == before
    assert result.only_in_v1 == ("a",)
    assert result.only_in_v2 == ()


def test_items_near_window_edges_reported_separately(owner, source):
    soon_after_since = SINCE + timedelta(minutes=EDGE_MINUTES - 1)
    soon_before_until = UNTIL - timedelta(minutes=EDGE_MINUTES - 1)
    add_v2_item(owner, source, "v2-start", soon_after_since)
    add_v2_item(owner, source, "v2-middle", NOON)

    result = run_compare(v1_snapshot(**{"v1-end": soon_before_until, "v1-middle": NOON}), owner)

    assert result.near_edges == ("v1-end", "v2-start")
    assert result.only_in_v1 == ("v1-middle",)
    assert result.only_in_v2 == ("v2-middle",)


def test_item_exactly_edge_minutes_from_the_edge_is_near(owner, source):
    result = run_compare(v1_snapshot(x=SINCE + timedelta(minutes=EDGE_MINUTES)), owner)

    assert result.near_edges == ("x",)


@pytest.fixture
def v1_file(v1_rows):
    """The shared v1 rows have three matches, all fetched 2026-03-01 10:00 UTC."""


def run_command(*args):
    out = StringIO()
    call_command("compare_v1", *args, stdout=out)
    return out.getvalue()


@pytest.mark.django_db(databases={"default", "v1"}, transaction=True)
def test_text_output_lists_counts_and_non_empty_lists(owner, source, v1_file):
    ten = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    add_v2_item(owner, source, "a", ten)
    add_v2_item(owner, source, "v2-only", ten)

    output = run_command("--owner", "maria", "--since", "2026-02-28", "--until", "2026-03-02")

    assert "matched: 1" in output
    assert "only in v1: 2" in output
    assert "only in v2: 1" in output
    assert "near edges: 0" in output
    assert "Only in v1\n  b\n  c" in output
    assert "Only in v2\n  v2-only" in output
    assert "Near the window edges" not in output


@pytest.mark.django_db(databases={"default", "v1"}, transaction=True)
def test_json_output_shape(owner, source, v1_file):
    add_v2_item(owner, source, "a", datetime(2026, 3, 1, 10, 0, tzinfo=UTC))

    data = json.loads(
        run_command("--owner", "maria", "--since", "2026-02-28", "--until", "2026-03-02", "--json")
    )

    assert data == {
        "window_start": "2026-02-28T00:00:00+00:00",
        "window_end": "2026-03-02T00:00:00+00:00",
        "only_in_v1": ["b", "c"],
        "only_in_v2": [],
        "near_edges": [],
        "matched": 1,
    }


@pytest.mark.django_db(databases={"default", "v1"}, transaction=True)
def test_default_edge_is_the_poll_interval(owner, source, v1_file):
    InstanceSettings.objects.update_or_create(
        pk=InstanceSettings.get().pk, defaults={"poll_interval_minutes": 60}
    )
    # v1 fixture rows are fetched at 10:00; the window starts 45 minutes earlier.
    output = run_command("--owner", "maria", "--since", "2026-03-01T09:15:00", "--json")

    assert json.loads(output)["near_edges"] == ["a", "b", "c"]


@pytest.mark.django_db(databases={"default", "v1"}, transaction=True)
@pytest.mark.parametrize(
    "arguments",
    [
        ["--since", "not-a-date"],
        ["--since", "2026-03-02", "--until", "2026-03-01"],
        ["--since", "2026-03-01", "--until", "2026-03-01"],
        ["--since", "2026-03-01", "--until", "garbage"],
    ],
)
def test_bad_dates_are_command_errors(owner, v1_file, arguments):
    with pytest.raises(CommandError):
        run_command("--owner", "maria", *arguments)


@pytest.mark.django_db(databases={"default", "v1"}, transaction=True)
def test_unknown_owner_is_a_command_error(v1_file):
    with pytest.raises(CommandError, match="nobody"):
        run_command("--owner", "nobody", "--since", "2026-03-01")


def test_a_bare_date_is_midnight_utc():
    assert parse_moment("2026-01-05") == datetime(2026, 1, 5, tzinfo=UTC)
    assert parse_moment("2026-01-05T10:30") == datetime(2026, 1, 5, 10, 30, tzinfo=UTC)
