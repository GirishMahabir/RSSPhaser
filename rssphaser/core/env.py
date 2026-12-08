"""Environment-variable helpers and settings builders used by rssphaser/settings.py."""

import os
from collections.abc import Mapping
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured

EXAMPLE_SECRET_KEYS = frozenset(
    {
        "please-change-me-to-a-long-random-string",
        "replace-me-with-python-secrets-token-urlsafe-50",
    }
)
EXAMPLE_ADMIN_PASSWORDS = frozenset({"replace-me-with-a-long-password"})
EXAMPLE_DB_PASSWORDS = frozenset({"rssphaser_password", "change-this-database-password"})

MIN_SECRET_KEY_LENGTH = 50
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


class Env:
    """Typed access to environment variables."""

    def __init__(self, environ: Mapping[str, str] | None = None):
        self._environ = os.environ if environ is None else environ

    def str(self, name, default=None):
        value = self._environ.get(name)
        return default if value is None or value == "" else value

    def bool(self, name, default):
        raw = self.str(name)
        if raw is None:
            return default
        lowered = raw.strip().lower()
        if lowered in _TRUE:
            return True
        if lowered in _FALSE:
            return False
        raise ImproperlyConfigured(f"{name} must be a boolean (1/0, true/false, yes/no, on/off)")

    def int(self, name, default):
        raw = self.str(name)
        if raw is None:
            return default
        try:
            return int(raw)
        except ValueError:
            raise ImproperlyConfigured(f"{name} must be an integer") from None

    def list(self, name, default):
        raw = self.str(name)
        if raw is None:
            return list(default)
        return [part.strip() for part in raw.split(",") if part.strip()]

    def secret(self, name, default=None):
        value = self.str(name)
        file_name = self.str(f"{name}_FILE")
        if value is not None and file_name is not None:
            raise ImproperlyConfigured(f"Set only one of {name} and {name}_FILE")
        if file_name is not None:
            try:
                with open(file_name, encoding="utf-8") as handle:
                    content = handle.read()
            except OSError as exc:
                raise ImproperlyConfigured(f"Cannot read {name}_FILE: {exc}") from exc
            return content.removesuffix("\n")
        return default if value is None else value

    def secret_list(self, name):
        """A comma-separated secret (variable or `<name>_FILE`) as a list; empty when unset."""
        raw = self.secret(name)
        return [part.strip() for part in raw.split(",") if part.strip()] if raw else []


def validate_secret_key(value):
    if not value:
        raise ImproperlyConfigured("SECRET_KEY is required")
    if value in EXAMPLE_SECRET_KEYS:
        raise ImproperlyConfigured("SECRET_KEY is still the example value; generate your own")
    if len(value) < MIN_SECRET_KEY_LENGTH:
        raise ImproperlyConfigured(
            f"SECRET_KEY must be at least {MIN_SECRET_KEY_LENGTH} characters long"
        )
    return value


def refuse_example(name, value, examples):
    if value in examples:
        raise ImproperlyConfigured(f"{name} is still the example value; set your own")


def database_config(env):
    engine = env.str("DB_ENGINE", "mariadb")
    if engine == "sqlite":
        return {
            "default": {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": env.str("DB_NAME", "db.sqlite3"),
            }
        }
    if engine == "mariadb":
        backend, port, options = "django.db.backends.mysql", "3306", {"charset": "utf8mb4"}
    elif engine == "postgresql":
        backend, port, options = "django.db.backends.postgresql", "5432", None
    else:
        raise ImproperlyConfigured(
            f"DB_ENGINE must be mariadb, postgresql or sqlite, not {engine!r}"
        )
    config = server_database(
        backend,
        name=env.str("DB_NAME"),
        user=env.str("DB_USER"),
        password=env.secret("DB_PASSWORD"),
        host=env.str("DB_HOST"),
        port=env.str("DB_PORT", port),
    )
    if options:
        config["OPTIONS"] = options
    return {"default": config}


def server_database(backend, *, name, user, password, host, port):
    """The settings entry shared by every database that lives on a server."""
    return {
        "ENGINE": backend,
        "NAME": name,
        "USER": user,
        "PASSWORD": password,
        "HOST": host,
        "PORT": port,
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
    }


def v1_database_config(env):
    """The `v1` alias holding a restored v1 dump, or nothing when V1_DB_NAME is unset.

    Server, user and password default to the v2 DB_* values. A v1 dump is MariaDB SQL, so
    production is MariaDB-only; V1_DB_ENGINE=sqlite exists for the test suite alone, so that
    every test leg can read a throwaway SQLite file instead of needing a second server.
    """
    name = env.str("V1_DB_NAME")
    if not name:
        return {}
    engine = env.str("V1_DB_ENGINE", "mariadb")
    if engine == "sqlite":
        return {"v1": {"ENGINE": "django.db.backends.sqlite3", "NAME": name}}
    if engine != "mariadb":
        raise ImproperlyConfigured(
            f"V1_DB_ENGINE must be mariadb (or sqlite in tests), not {engine!r}"
        )
    config = server_database(
        "django.db.backends.mysql",
        name=name,
        user=env.str("V1_DB_USER", env.str("DB_USER")),
        password=_v1_password(env),
        host=env.str("V1_DB_HOST", env.str("DB_HOST")),
        port=env.str("V1_DB_PORT", env.str("DB_PORT", "3306")),
    )
    config["OPTIONS"] = {"charset": "utf8mb4"}
    return {"v1": config}


def _v1_password(env):
    """V1_DB_PASSWORD (or _FILE) when either is set, else the v2 database password."""
    if env.str("V1_DB_PASSWORD") is not None or env.str("V1_DB_PASSWORD_FILE") is not None:
        return env.secret("V1_DB_PASSWORD")
    return env.secret("DB_PASSWORD")


SMTP_BACKEND = "django.core.mail.backends.smtp.EmailBackend"


def _default_smtp_options(env):
    host = env.str("EMAIL_HOST")
    if not host:
        return None
    return {
        "host": host,
        "timeout": 10,
        "port": env.int("EMAIL_PORT", 587),
        "username": env.str("EMAIL_HOST_USER"),
        "password": env.secret("EMAIL_HOST_PASSWORD"),
        "use_tls": env.bool("EMAIL_USE_TLS", True),
        "use_ssl": env.bool("EMAIL_USE_SSL", False),
    }


def _digest_smtp_options(env):
    """Each DIGEST_EMAIL_* setting that is not given falls back to its EMAIL_* twin, so digests
    may go through another SMTP account by naming only what differs."""
    host = env.str("DIGEST_EMAIL_HOST", env.str("EMAIL_HOST"))
    if not host:
        return None
    return {
        "host": host,
        "timeout": 10,
        "port": env.int("DIGEST_EMAIL_PORT", env.int("EMAIL_PORT", 587)),
        "username": env.str("DIGEST_EMAIL_HOST_USER", env.str("EMAIL_HOST_USER")),
        "password": env.secret("DIGEST_EMAIL_HOST_PASSWORD", env.secret("EMAIL_HOST_PASSWORD")),
        "use_tls": env.bool("DIGEST_EMAIL_USE_TLS", env.bool("EMAIL_USE_TLS", True)),
        "use_ssl": env.bool("DIGEST_EMAIL_USE_SSL", env.bool("EMAIL_USE_SSL", False)),
    }


def _mailer(options, debug):
    """The mailer entry for SMTP options; without them, console (debug) or nothing is sent."""
    if options:
        return {"BACKEND": SMTP_BACKEND, "OPTIONS": options}
    if debug:
        return {"BACKEND": "django.core.mail.backends.console.EmailBackend"}
    return {"BACKEND": "django.core.mail.backends.dummy.EmailBackend"}


def mailers_config(env, debug):
    return {
        "default": _mailer(_default_smtp_options(env), debug),
        "digests": _mailer(_digest_smtp_options(env), debug),
    }


def public_url_parts(url):
    example = "e.g. https://news.example.org"
    parts = urlsplit(url or "")
    try:
        parts.port  # noqa: B018 - raises ValueError for a malformed port
    except ValueError:
        raise ImproperlyConfigured(f"PUBLIC_BASE_URL has an invalid port, {example}") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ImproperlyConfigured(
            f"PUBLIC_BASE_URL must start with http:// or https:// and name a host, {example}"
        )
    if "@" in parts.netloc or parts.query or parts.fragment or "?" in url or "#" in url:
        raise ImproperlyConfigured(
            f"PUBLIC_BASE_URL must not contain credentials, a query or a fragment, {example}"
        )
    return f"{parts.scheme}://{parts.netloc}", parts.hostname, parts.scheme == "https"
