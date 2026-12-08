import re
import subprocess
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.db import connections

from rssphaser.accounts.models import User
from rssphaser.articles.models import Article, InboxItem
from rssphaser.core.models import InstanceSettings
from rssphaser.filtering.models import Keyword
from rssphaser.sources.models import Source, Subscription

# transaction=True: SQLite cannot create tables for the v1 models inside the per-test transaction.
pytestmark = pytest.mark.django_db(databases={"default", "v1"}, transaction=True)

SCRIPT = Path(__file__).resolve().parents[3] / "deploy" / "import-v1.sh"
V2_MODELS = (Source, Subscription, Keyword, Article, InboxItem)


@pytest.fixture
def admin(db):
    return User.objects.create_user("admin")


def run_import(*args):
    out = StringIO()
    call_command("import_v1", *args, stdout=out)
    return out.getvalue()


def row_counts():
    return {model.__name__: model.objects.count() for model in V2_MODELS}


def test_command_reports_counts(admin, v1_rows):
    output = run_import("--owner", "admin")

    assert "sources_created: 2" in output
    assert "keywords_created: 2" in output
    assert "articles_created: 3" in output
    assert "inbox_items_created: 3" in output
    assert "legacy_feed_user: admin" in output
    assert "dry run" not in output
    assert Article.objects.count() == 3


def test_report_lists_the_label_of_each_placeholder(admin, v1_rows):
    output = run_import("--owner", "admin")

    assert re.search(r"^placeholders_created: \d+$", output, re.MULTILINE)
    assert re.search(r"^placeholder_labels: ", output, re.MULTILINE)


def test_dry_run_and_failure_leave_no_rows(admin, v1_rows, monkeypatch):
    before = row_counts()
    legacy_user_before = InstanceSettings.get().legacy_feed_user

    output = run_import("--owner", "admin", "--dry-run")

    assert "articles_created: 3" in output
    assert "dry run: nothing saved" in output
    assert row_counts() == before
    assert InstanceSettings.get().legacy_feed_user == legacy_user_before

    def fail(*args, **kwargs):
        raise RuntimeError("injected failure after the sources")

    monkeypatch.setattr("rssphaser.legacy_v1.importer._import_keywords", fail)
    with pytest.raises(RuntimeError):
        run_import("--owner", "admin")
    assert row_counts() == before


def test_missing_v1_alias_explains_itself(admin, monkeypatch):
    monkeypatch.delitem(connections.databases, "v1")

    with pytest.raises(CommandError, match="V1_DB_NAME"):
        run_import("--owner", "admin")


def test_unreadable_v1_database_is_a_command_error(admin):
    # No v1 tables exist here: reading them fails the way a missing database does.
    with pytest.raises(CommandError, match="Cannot read the v1 database"):
        run_import("--owner", "admin")


def test_unknown_owner_is_a_command_error(v1_rows):
    with pytest.raises(CommandError, match="nobody"):
        run_import("--owner", "nobody")


def test_import_script_removes_the_container_on_every_exit():
    script = SCRIPT.read_text()

    assert re.search(r"^set -euo pipefail$", script, re.MULTILINE)
    trap = re.search(r"^\s*trap (\w+) EXIT$", script, re.MULTILINE)
    assert trap, "the script must clean up in an EXIT trap"
    cleanup = re.search(rf"^{trap.group(1)}\(\) \{{.*?^\}}", script, re.MULTILINE | re.DOTALL)
    assert cleanup and "rm -s -f -v v1db" in cleanup.group(0)
    assert "GRANT" not in script
    assert script.index("trap cleanup EXIT") < script.index("up -d --wait")


def test_import_script_filters_the_database_statements_of_a_dump():
    script = SCRIPT.read_text()

    assert "/^CREATE DATABASE /d" in script
    assert "/^USE `/d" in script


def test_import_script_never_puts_a_password_on_a_command_line():
    script = SCRIPT.read_text()

    assert not re.search(r"(?<![\w-])-p\S", script)
    assert "--password" not in script


def run_script(*args):
    return subprocess.run(  # noqa: S603 - our own script
        ["bash", str(SCRIPT), *args],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["import", "dump.sql"],
        ["restore", "dump.sql", "admin"],
        ["import", "dump.sql", "admin", "--dry-runn"],
        ["import", "dump.sql", "admin", "--dry-run", "extra"],
    ],
)
def test_import_script_usage_errors_exit_2_and_list_both_subcommands(arguments):
    result = run_script(*arguments)

    assert result.returncode == 2
    assert "import-v1.sh import" in result.stderr
    assert "import-v1.sh compare" in result.stderr


def test_import_script_unreadable_dump_exits_2(tmp_path):
    result = run_script("compare", str(tmp_path / "missing.sql"), "admin", "--since", "2026-01-05")

    assert result.returncode == 2
    assert "cannot read" in result.stderr


def test_import_script_uses_prefixed_variables_and_never_the_compose_ones():
    script = SCRIPT.read_text()

    assert "V2_COMPOSE_FILE" in script and "V2_ENV_FILE" in script
    code = "\n".join(line for line in script.splitlines() if not line.startswith("#"))
    assert not re.search(r"(?<![\w])(COMPOSE_FILE|ENV_FILE)\b", code)


def test_import_script_never_names_the_production_db_service():
    script = SCRIPT.read_text()

    assert not re.search(r"\b(exec|run|up|rm)\b[^\n]*\bdb\b", script)
