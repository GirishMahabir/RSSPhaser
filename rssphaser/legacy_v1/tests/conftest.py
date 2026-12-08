"""A throwaway v1 database for the legacy_v1 tests: the four v1 tables, created and dropped."""

from datetime import UTC, datetime

import pytest

V1_ALIAS = "v1"
V1_MODEL_NAMES = ("V1Source", "V1Keyword", "V1Match", "V1AppState")


def _v1_models():
    from rssphaser.legacy_v1 import models

    return [getattr(models, name) for name in V1_MODEL_NAMES]


@pytest.fixture
def v1_tables(db):
    """Create the v1 tables in the test v1 database; drop them afterwards."""
    from django.db import connections

    models = _v1_models()
    with connections[V1_ALIAS].schema_editor() as editor:
        for model in models:
            editor.create_model(model)
    yield
    with connections[V1_ALIAS].schema_editor() as editor:
        for model in reversed(models):
            editor.delete_model(model)


@pytest.fixture
def v1_rows(v1_tables):
    """Fill the v1 tables with two sources, two keywords, three matches and two settings.

    Rows are saved with an explicit `using`: the router refuses every other write to v1.
    """
    from rssphaser.legacy_v1.models import V1AppState, V1Keyword, V1Match, V1Source

    created = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
    rows = [
        V1Source(
            id=2, name="Beta", url="https://b.example/feed", enabled=False, created_at=created
        ),
        V1Source(
            id=1, name="Alpha", url="https://a.example/feed", enabled=True, created_at=created
        ),
        V1Keyword(id=1, term="ransomware", mode="word", enabled=True, created_at=created),
        V1Keyword(id=2, term="CVE-", mode="contains", enabled=False, created_at=created),
        V1Match(
            id=3,
            source_id=2,
            dedup_id="c",
            title="Third",
            link="https://b.example/3",
            body=None,
            author=None,
            source_name=None,
            published_at=None,
            fetched_at=created,
        ),
        V1Match(
            id=1,
            source_id=1,
            dedup_id="a",
            title="First",
            link="https://a.example/1",
            body="Body",
            author="Ann",
            source_name="Alpha",
            published_at=created,
            fetched_at=created,
        ),
        V1Match(
            id=2,
            source_id=1,
            dedup_id="b",
            title="Second",
            link="https://a.example/2",
            body="",
            author="",
            source_name="Alpha",
            published_at=created,
            fetched_at=created,
        ),
        V1AppState(key="poll_interval_minutes", value="15"),
        V1AppState(key="initialized", value="1"),
    ]
    for row in rows:
        row.save(using=V1_ALIAS, force_insert=True)
