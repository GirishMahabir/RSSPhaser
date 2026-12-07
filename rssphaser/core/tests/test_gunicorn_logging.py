from datetime import timedelta
from types import SimpleNamespace

from gunicorn.config import Config

from rssphaser.core.gunicorn_logging import RedactingLogger
from rssphaser.core.redaction import redact


def test_redact_replaces_token():
    assert redact("/f/abcDEF123_-x/rss.xml") == "/f/[redacted]/rss.xml"


def test_redact_leaves_other_paths_alone():
    assert redact("/feed.xml") == "/feed.xml"
    assert redact("/w/team/") == "/w/team/"


def test_access_log_atoms_redact_the_token():
    environ = {
        "REQUEST_METHOD": "GET",
        "RAW_URI": "/f/secretTOKEN_1-2/rss.xml",
        "PATH_INFO": "/f/secretTOKEN_1-2/rss.xml",
        "SERVER_PROTOCOL": "HTTP/1.1",
    }
    response = SimpleNamespace(status="200 OK", headers=[], sent=10)
    logger = RedactingLogger(Config())
    atoms = logger.atoms(response, [], environ, timedelta(seconds=1))
    assert atoms["r"] == "GET /f/[redacted]/rss.xml HTTP/1.1"
    assert atoms["U"] == "/f/[redacted]/rss.xml"
