"""`migrate` alone must leave a database ready for sign-in (the test runner would hide a gap)."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _manage(db_file, *args):
    env = {
        "PATH": os.environ["PATH"],
        "DJANGO_SETTINGS_MODULE": "rssphaser.settings",
        "SECRET_KEY": "subprocess-secret-key-" + "x" * 40,
        "DB_ENGINE": "sqlite",
        "DB_NAME": str(db_file),
        "PUBLIC_BASE_URL": "http://testserver",
        "STATIC_MANIFEST": "0",
    }
    return subprocess.run(  # noqa: S603 - fixed interpreter and manage.py, test-chosen arguments
        [sys.executable, "manage.py", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def _tables(db_file):
    with sqlite3.connect(db_file) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {name for (name,) in rows}


def test_migrate_creates_the_cache_table(tmp_path):
    db_file = tmp_path / "fresh.sqlite3"
    result = _manage(db_file, "migrate", "-v0")
    assert result.returncode == 0, result.stderr
    assert "rssphaser_cache" in _tables(db_file)


def test_migrate_twice_succeeds(tmp_path):
    db_file = tmp_path / "twice.sqlite3"
    assert _manage(db_file, "migrate", "-v0").returncode == 0
    second = _manage(db_file, "migrate", "-v0")
    assert second.returncode == 0, second.stderr


def test_failed_sign_in_works_on_a_freshly_migrated_database(tmp_path):
    db_file = tmp_path / "signin.sqlite3"
    assert _manage(db_file, "migrate", "-v0").returncode == 0
    code = (
        "from django.test import Client\n"
        "r = Client().post('/accounts/login/', {'login': 'nobody', 'password': 'x' * 12})\n"
        "print('status', r.status_code)\n"
    )
    result = _manage(db_file, "shell", "-c", code)
    assert "status 200" in result.stdout, result.stderr
