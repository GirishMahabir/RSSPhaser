import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]


def _run_setup(extra_env):
    env = {
        "PATH": os.environ["PATH"],
        "DJANGO_SETTINGS_MODULE": "rssphaser.settings",
        **extra_env,
    }
    return subprocess.run(
        [sys.executable, "-c", "import django; django.setup()"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def test_example_secret_key_refuses_to_start():
    result = _run_setup({"SECRET_KEY": "please-change-me-to-a-long-random-string"})
    assert result.returncode != 0
    assert "SECRET_KEY" in result.stderr


def test_build_mode_needs_no_configuration():
    result = _run_setup({"DJANGO_BUILD": "1"})
    assert result.returncode == 0, result.stderr
