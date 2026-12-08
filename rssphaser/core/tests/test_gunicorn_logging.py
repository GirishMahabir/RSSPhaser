import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from gunicorn.config import Config
from gunicorn.glogging import SafeAtoms

from rssphaser.core.gunicorn_logging import ACCESS_LOG_FORMAT, RedactingLogger
from rssphaser.core.redaction import redact

DOCKERFILE = Path(__file__).resolve().parents[3] / "Dockerfile.v2"


def test_redact_replaces_token():
    assert redact("/f/abcDEF123_-x/rss.xml") == "/f/[redacted]/rss.xml"


def test_redact_leaves_other_paths_alone():
    assert redact("/feed.xml") == "/feed.xml"
    assert redact("/w/team/") == "/w/team/"


def test_redact_hides_password_reset_and_invitation_keys():
    path = "/accounts/password/reset/key/3f-c1a2b3-4d5e6f7a8b9c0d1e2f3a4b5c6d7e8f90/"
    assert redact(path) == "/accounts/password/reset/key/[redacted]/"


def test_redact_hides_email_confirmation_keys():
    path = "/accounts/confirm-email/MQ:1tABcd:Zx9_-yQ/"
    assert redact(path) == "/accounts/confirm-email/[redacted]/"


def _atoms_for(path, headers=()):
    environ = {
        "REQUEST_METHOD": "GET",
        "RAW_URI": path,
        "PATH_INFO": path,
        "SERVER_PROTOCOL": "HTTP/1.1",
    }
    response = SimpleNamespace(status="200 OK", headers=list(headers), sent=10)
    return RedactingLogger(Config()).atoms(response, [], environ, timedelta(seconds=1))


def test_access_log_atoms_redact_the_token():
    atoms = _atoms_for("/f/secretTOKEN_1-2/rss.xml")
    assert atoms["r"] == "GET /f/[redacted]/rss.xml HTTP/1.1"
    assert atoms["U"] == "/f/[redacted]/rss.xml"


def test_access_log_atoms_redact_reset_and_confirmation_keys():
    reset = _atoms_for("/accounts/password/reset/key/3f-c1a2b3-4d5e6f/")
    assert reset["U"] == "/accounts/password/reset/key/[redacted]/"
    assert "4d5e6f" not in reset["r"]
    confirm = _atoms_for("/accounts/confirm-email/MQ:1tABcd:Zx9/")
    assert "Zx9" not in confirm["r"]


def test_access_log_line_carries_the_request_id():
    atoms = _atoms_for("/inbox/", headers=[("X-Request-ID", "req-42")])
    line = ACCESS_LOG_FORMAT % SafeAtoms(atoms)
    assert line.endswith(" req-42")


def test_the_image_starts_gunicorn_with_that_access_log_format():
    command_line = next(
        line for line in DOCKERFILE.read_text().splitlines() if line.startswith("CMD ")
    )
    arguments = json.loads(command_line.removeprefix("CMD "))
    assert arguments[arguments.index("--access-logformat") + 1] == ACCESS_LOG_FORMAT
