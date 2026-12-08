import json
import logging
import sys
from datetime import UTC, datetime

import pytest
from django.http import HttpResponse
from django.test import RequestFactory

from rssphaser.accounts.models import User
from rssphaser.core.logging import (
    JsonFormatter,
    RequestIdMiddleware,
    TextFormatter,
    current_request_id,
)

FORMATTED_KEYS = {"time", "level", "logger", "message", "request_id"}


def make_record(message="hello", args=(), **extra):
    record = logging.LogRecord("rssphaser.test", logging.INFO, __file__, 1, message, args, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def run_middleware(header_value=None, view=None):
    request = RequestFactory().get(
        "/", headers={"X-Request-ID": header_value} if header_value else {}
    )
    middleware = RequestIdMiddleware(view or (lambda request: HttpResponse("ok")))
    return middleware(request)


def test_request_id_header_set_and_reused():
    assert run_middleware("abc-123")["X-Request-ID"] == "abc-123"
    generated = run_middleware()["X-Request-ID"]
    assert len(generated) == 32
    for invalid in ("x" * 65, "a b"):
        replaced = run_middleware(invalid)["X-Request-ID"]
        assert replaced != invalid and len(replaced) == 32


def test_request_id_is_empty_outside_a_request():
    run_middleware("abc-123")
    assert current_request_id() == ""


def test_json_formatter_fields():
    line = JsonFormatter().format(make_record("hi %s", ("there",), source_id=3, secret="no"))
    data = json.loads(line)
    assert set(data) == FORMATTED_KEYS | {"source_id"}
    assert data["message"] == "hi there" and data["source_id"] == 3
    assert data["level"] == "INFO" and data["logger"] == "rssphaser.test"
    assert data["time"].endswith("+00:00")


def test_json_formatter_includes_traceback():
    try:
        raise ValueError("boom")
    except ValueError:
        record = make_record()
        record.exc_info = sys.exc_info()
    assert "ValueError: boom" in json.loads(JsonFormatter().format(record))["exc"]


def test_log_line_carries_request_id():
    seen = []

    class Capture(logging.Handler):
        def emit(self, record):
            seen.append(JsonFormatter().format(record))

    logger = logging.getLogger("rssphaser.test_request_id")
    handler = Capture()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

    def view(request):
        logger.info("inside")
        return HttpResponse("ok")

    try:
        response = run_middleware("req-42", view)
    finally:
        logger.removeHandler(handler)
    assert json.loads(seen[0])["request_id"] == response["X-Request-ID"] == "req-42"


@pytest.mark.parametrize("formatter_class", [JsonFormatter, TextFormatter])
def test_formatters_redact_feed_token_in_message(formatter_class):
    line = formatter_class().format(make_record("fetched /f/secretTOKEN_1-2/rss.xml"))
    assert "secretTOKEN" not in line and "/f/[redacted]/rss.xml" in line


@pytest.mark.parametrize("formatter_class", [JsonFormatter, TextFormatter])
def test_formatters_redact_reset_keys_in_message(formatter_class):
    record = make_record("GET /accounts/password/reset/key/3f-secretKEY/ 200")
    line = formatter_class().format(record)
    assert "secretKEY" not in line and "/accounts/password/reset/key/[redacted]/" in line


def test_text_formatter_shows_request_id():
    lines = []

    def view(request):
        lines.append(TextFormatter().format(make_record("hello")))
        return HttpResponse("ok")

    run_middleware("abc-123", view)
    assert "abc-123" in lines[0] and "hello" in lines[0]


def test_extras_that_json_cannot_encode_do_not_drop_the_line():
    user = User(username="alice")
    when = datetime(2026, 1, 2, tzinfo=UTC)
    data = json.loads(JsonFormatter().format(make_record(source_id=when, user_id=user)))
    assert data["source_id"] == str(when) and data["user_id"] == str(user)


def test_request_id_does_not_leak_after_a_failing_view():
    def failing_view(request):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        run_middleware("req-1", failing_view)
    assert current_request_id() == ""
    seen = []
    run_middleware(None, lambda request: seen.append(current_request_id()) or HttpResponse())
    assert seen[0] != "req-1"
