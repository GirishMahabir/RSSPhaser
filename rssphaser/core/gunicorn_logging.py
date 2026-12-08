"""Keep secrets out of logs: feed tokens and account keys are part of a URL path."""

from gunicorn.glogging import Logger

from rssphaser.core.redaction import redact

# Gunicorn access-log fields that hold the request path.
PATH_ATOMS = ("r", "U")


class RedactingLogger(Logger):
    """Gunicorn logger whose access log lines never contain a secret from a URL path."""

    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        for name in PATH_ATOMS:
            atoms[name] = redact(atoms[name])
        return atoms
