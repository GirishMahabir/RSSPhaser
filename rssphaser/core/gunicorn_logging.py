"""Keep feed tokens out of logs: the token is part of the URL path."""

import logging
import re

from gunicorn.glogging import Logger

# Fixed pattern, no user input: the token alphabet of secrets.token_urlsafe.
TOKEN_PATH_PATTERN = re.compile(r"/f/[A-Za-z0-9_-]+/")
REDACTED_PATH = "/f/[redacted]/"
# Gunicorn access-log fields that hold the request path.
PATH_ATOMS = ("r", "U")


def redact(path: str) -> str:
    """Replace the token in ``/f/<token>/`` with a placeholder."""
    return TOKEN_PATH_PATTERN.sub(REDACTED_PATH, path)


class RedactingLogger(Logger):
    """Gunicorn logger whose access log lines never contain a feed token."""

    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        for name in PATH_ATOMS:
            atoms[name] = redact(atoms[name])
        return atoms


class RedactTokenFilter(logging.Filter):
    """Log filter that redacts tokens in the arguments of a record, such as a 404 path."""

    def filter(self, record):
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        return True
