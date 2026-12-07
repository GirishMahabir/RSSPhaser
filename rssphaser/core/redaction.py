"""Keep feed tokens out of logs: the token is part of the URL path."""

import re

# Fixed pattern, no user input: the token alphabet of secrets.token_urlsafe.
TOKEN_PATH_PATTERN = re.compile(r"/f/[A-Za-z0-9_-]+/")
REDACTED_PATH = "/f/[redacted]/"


def redact(path: str) -> str:
    """Replace the token in ``/f/<token>/`` with a placeholder."""
    return TOKEN_PATH_PATTERN.sub(REDACTED_PATH, path)
