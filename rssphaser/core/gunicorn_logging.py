"""Keep secrets out of logs: feed tokens and account keys are part of a URL path."""

from gunicorn.glogging import Logger

from rssphaser.core.redaction import redact

# Gunicorn's default access-log format plus the request id the site puts on every response, so
# an access line can be matched to the application's own lines. Dockerfile.v2 passes this
# string to gunicorn (a test keeps the two equal).
ACCESS_LOG_FORMAT = (
    '%(h)s %(l)s %(u)s %(t)s "%(r)s" %(s)s %(b)s "%(f)s" "%(a)s" %({x-request-id}o)s'
)

# Gunicorn access-log fields that hold the request path.
PATH_ATOMS = ("r", "U")


class RedactingLogger(Logger):
    """Gunicorn logger whose access log lines never contain a secret from a URL path."""

    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        for name in PATH_ATOMS:
            atoms[name] = redact(atoms[name])
        return atoms
