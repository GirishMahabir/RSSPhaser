"""Request identifiers and the log formats: one JSON object per line, or readable text."""

import json
import logging
import re
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime

from rssphaser.core.redaction import redact

REQUEST_ID_HEADER = "X-Request-ID"
# An incoming id is echoed into logs and a header, so accept only a harmless shape.
VALID_REQUEST_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
# Record attributes (passed as ``extra=``) that reach the JSON line; nothing else does.
EXTRA_FIELDS = ("source_id", "workspace_id", "job", "user_id", "status", "duration_ms")

_request_id = ContextVar("request_id", default="")


def current_request_id() -> str:
    """The id of the request being served, or "" outside a request."""
    return _request_id.get()


def _request_id_for(request) -> str:
    incoming = request.headers.get(REQUEST_ID_HEADER, "")
    return incoming if VALID_REQUEST_ID.fullmatch(incoming) else uuid.uuid4().hex


class RequestIdMiddleware:
    """Give every request an id, visible in its log lines and in the response."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = _request_id_for(request)
        token = _request_id.set(request_id)
        try:
            response = self.get_response(request)
        finally:
            _request_id.reset(token)
        response[REQUEST_ID_HEADER] = request_id
        return response


class RedactTokenFilter(logging.Filter):
    """Hides feed tokens in a record's message, whatever formatter a handler uses.

    Two layers on purpose: this filter covers the message and arguments for any handler;
    the formatter below also covers what only exists once formatted, such as a traceback.
    """

    def filter(self, record):
        record.msg = redact(record.getMessage())
        record.args = None
        return True


class RedactingFormatter(logging.Formatter):
    """Builds the whole line, then hides feed tokens in it (the token is part of the URL)."""

    def format(self, record):
        return redact(self.format_line(record))

    def format_line(self, record):
        return super().format(record)


class JsonFormatter(RedactingFormatter):
    def format_line(self, record):
        return json.dumps(self._fields(record), default=str)

    def _fields(self, record):
        fields = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": current_request_id(),
        }
        fields.update({k: getattr(record, k) for k in EXTRA_FIELDS if hasattr(record, k)})
        if record.exc_info:
            fields["exc"] = self.formatException(record.exc_info)
        return fields


class TextFormatter(RedactingFormatter):
    """Developer-friendly lines; the request id is shown when there is one."""

    def __init__(self):
        super().__init__("%(asctime)s %(levelname)s %(name)s%(request_suffix)s: %(message)s")

    def format_line(self, record):
        request_id = current_request_id()
        record.request_suffix = f" [{request_id}]" if request_id else ""
        return super().format_line(record)
