"""deploy/backup.sh: retention, partial files and status files, with a stub mariadb-dump."""

import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "deploy" / "backup.sh"
OLD_DUMP_COUNT = 16
KEEP = 14

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="bash is required")


def seed_old_dumps(backup_dir):
    """Create old dumps with sortable names; return their names oldest first."""
    names = [f"rssphaser-202001{day:02d}T000000Z.sql.gz" for day in range(1, OLD_DUMP_COUNT + 1)]
    for name in names:
        (backup_dir / name).write_bytes(b"old")
    return names


def script_environment(tmp_path, dump_command):
    """A backup directory and an environment whose mariadb-dump is a stub running the command."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir()
    stub = stub_dir / "mariadb-dump"
    stub.write_text(f"#!/bin/sh\n{dump_command}\n")
    stub.chmod(0o755)
    environment = {
        **os.environ,
        "PATH": f"{stub_dir}:{os.environ['PATH']}",
        "BACKUP_DIR": str(backup_dir),
        "DB_HOST": "db",
        "DB_USER": "user",
        "DB_NAME": "name",
    }
    return backup_dir, environment


def run_backup(tmp_path, dump_command, old_dumps=False):
    """Run `backup.sh once` with a stub mariadb-dump running the given shell command.

    Returns the backup directory, the names of the seeded old dumps and the process result.
    """
    backup_dir, environment = script_environment(tmp_path, dump_command)
    old_names = seed_old_dumps(backup_dir) if old_dumps else []
    # Fixed command line and a script from this repository: nothing untrusted reaches the shell.
    result = subprocess.run(  # noqa: S603
        ["bash", str(SCRIPT), "once"],  # noqa: S607
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    return backup_dir, old_names, result


def mode_of(path):
    return path.stat().st_mode & 0o777


def dumps_in(backup_dir):
    return sorted(path.name for path in backup_dir.glob("rssphaser-*.sql.gz"))


def test_success_keeps_the_newest_fourteen_and_writes_last_success(tmp_path):
    backup_dir, old_names, result = run_backup(
        tmp_path, "echo 'CREATE TABLE t (a int);'", old_dumps=True
    )

    assert result.returncode == 0, result.stderr
    remaining = dumps_in(backup_dir)
    assert len(remaining) == KEEP
    new_dump = [name for name in remaining if name not in old_names]
    assert len(new_dump) == 1
    assert remaining[-1] == new_dump[0]
    assert old_names[0] not in remaining
    assert (backup_dir / "last-success").read_text().strip().endswith(new_dump[0])
    # Other containers read the status files; the dumps themselves stay private.
    assert mode_of(backup_dir / "last-success") == 0o644
    assert mode_of(backup_dir / new_dump[0]) == 0o600
    assert not (backup_dir / "last-failure").exists()


def test_failure_leaves_no_new_dump_or_partial_and_writes_last_failure(tmp_path):
    backup_dir, _, result = run_backup(tmp_path, "echo partial output; exit 1")

    assert result.returncode == 1
    assert dumps_in(backup_dir) == []
    assert list(backup_dir.glob("*.partial")) == []
    assert "mariadb-dump failed" in (backup_dir / "last-failure").read_text()
    assert mode_of(backup_dir / "last-failure") == 0o644
    assert not (backup_dir / "last-success").exists()


def test_daily_mode_takes_a_first_backup_at_start(tmp_path):
    # Without it a new deployment shows no backup for up to a day, and cannot tell "waiting"
    # from "never runs". The loop never ends, so stop it once the first backup is written.
    backup_dir, environment = script_environment(tmp_path, "echo 'CREATE TABLE t (a int);'")
    # A fixed command line and a script from this repository: nothing untrusted is run.
    process = subprocess.Popen(  # noqa: S603
        ["bash", str(SCRIPT), "daily"],  # noqa: S607
        env=environment,
        start_new_session=True,  # so the group can be stopped, including its waiting "sleep"
    )
    try:
        deadline = time.monotonic() + 10
        while not (backup_dir / "last-success").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
    finally:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait()

    assert (backup_dir / "last-success").exists()
    assert len(dumps_in(backup_dir)) == 1
