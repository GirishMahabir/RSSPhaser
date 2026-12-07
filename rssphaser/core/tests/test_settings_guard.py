import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]


def _run_setup(extra_env, code=""):
    env = {
        "PATH": os.environ["PATH"],
        "DJANGO_SETTINGS_MODULE": "rssphaser.settings",
        **extra_env,
    }
    return subprocess.run(  # noqa: S603 - fixed interpreter, test-chosen code
        [sys.executable, "-c", "import django; django.setup()\n" + code],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def test_example_secret_key_refuses_to_start():
    result = _run_setup({"SECRET_KEY": "please-change-me-to-a-long-random-string"})
    assert result.returncode != 0
    assert "SECRET_KEY" in result.stderr


VALID = {
    "SECRET_KEY": "guard-test-secret-key-" + "x" * 40,
    "PUBLIC_BASE_URL": "https://news.example.org",
}


@pytest.mark.parametrize("password", ["change-this-database-password", "rssphaser_password"])
def test_example_db_password_refuses_to_start(password):
    result = _run_setup(
        {
            **VALID,
            "DB_ENGINE": "mariadb",
            "DB_NAME": "n",
            "DB_USER": "u",
            "DB_PASSWORD": password,
        }
    )
    assert result.returncode != 0
    assert "DB_PASSWORD is still the example value" in result.stderr


def test_secret_key_fallbacks_may_come_from_a_file(tmp_path):
    secret_file = tmp_path / "fallbacks"
    secret_file.write_text("older-key-one,older-key-two\n")
    result = _run_setup(
        {**VALID, "DB_ENGINE": "sqlite", "SECRET_KEY_FALLBACKS_FILE": str(secret_file)},
        code="from django.conf import settings; print(settings.SECRET_KEY_FALLBACKS)",
    )
    assert result.returncode == 0, result.stderr
    assert "['older-key-one', 'older-key-two']" in result.stdout


def test_build_mode_needs_no_configuration():
    result = _run_setup({"DJANGO_BUILD": "1"})
    assert result.returncode == 0, result.stderr


LOGGING_CHECK = """
import io, logging, logging.config, sys
from django.conf import settings
logging.config.dictConfig(settings.LOGGING)
loggers = [logging.getLogger(n) for n in ("rssphaser.x", "django.request", "django.server")]
streams = []
for logger in loggers:
    for handler in logger.handlers or logging.getLogger().handlers:
        handler.setStream(io.StringIO())
        streams.append(handler.stream)
for logger in loggers:
    try:
        raise ValueError("failed for /f/TRAceTOKEN-1_x/rss.xml")
    except ValueError:
        logger.error("Not Found: %s", "/f/ARGtoken-2/rss.xml", exc_info=True)
sys.stdout.write("".join(stream.getvalue() for stream in streams))
"""


@pytest.mark.parametrize("log_format", ["json", "text"])
def test_every_configured_log_handler_hides_feed_tokens(log_format):
    result = _run_setup({**VALID, "DB_ENGINE": "sqlite", "LOG_FORMAT": log_format}, LOGGING_CHECK)
    assert result.returncode == 0, result.stderr
    assert "/f/[redacted]/" in result.stdout
    assert "TRAceTOKEN" not in result.stdout and "ARGtoken" not in result.stdout
    assert result.stdout.count("Not Found") == 3


def test_unknown_log_format_refuses_to_start():
    result = _run_setup({**VALID, "DB_ENGINE": "sqlite", "LOG_FORMAT": "xml"})
    assert result.returncode != 0
    assert "LOG_FORMAT must be json or text" in result.stderr
