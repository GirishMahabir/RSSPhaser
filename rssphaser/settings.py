"""RSSPhaser settings, configured entirely from the environment."""

import secrets
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.utils.csp import CSP

from rssphaser.core.env import (
    EXAMPLE_DB_PASSWORDS,
    Env,
    database_config,
    mailers_config,
    public_url_parts,
    refuse_example,
    v1_database_config,
    validate_secret_key,
)

BASE_DIR = Path(__file__).resolve().parent.parent

env = Env()
DJANGO_BUILD = env.bool("DJANGO_BUILD", False)
DEBUG = env.bool("DEBUG", False)

if DJANGO_BUILD:
    SECRET_KEY = secrets.token_urlsafe(50)
else:
    SECRET_KEY = validate_secret_key(env.secret("SECRET_KEY"))
SECRET_KEY_FALLBACKS = env.secret_list("SECRET_KEY_FALLBACKS")
# Optional: raises the GitHub API rate limit for the github_advisories source type.
GITHUB_TOKEN = env.secret("GITHUB_TOKEN", "")
# Optional: raises the NVD API request rate for the nvd source type.
NVD_API_KEY = env.secret("NVD_API_KEY", "")
# Optional: /metrics answers only when this is set (otherwise it is a 404); scrapes send it
# as a Bearer token.
METRICS_TOKEN = env.secret("METRICS_TOKEN", "")

PUBLIC_BASE_URL = env.str("PUBLIC_BASE_URL")
if PUBLIC_BASE_URL is None:
    if not (DEBUG or DJANGO_BUILD):
        raise ImproperlyConfigured("PUBLIC_BASE_URL is required")
    PUBLIC_BASE_URL = "http://localhost:8000"
PUBLIC_ORIGIN, PUBLIC_HOST, PUBLIC_IS_HTTPS = public_url_parts(PUBLIC_BASE_URL)

ALLOWED_HOSTS = [PUBLIC_HOST, "localhost", "127.0.0.1", *env.list("ALLOWED_HOSTS_EXTRA", [])]
CSRF_TRUSTED_ORIGINS = [PUBLIC_ORIGIN]
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = PUBLIC_IS_HTTPS
TRUST_PROXY_HEADERS = env.bool("TRUST_PROXY_HEADERS", True)
if TRUST_PROXY_HEADERS:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", 31536000 if PUBLIC_IS_HTTPS else 0)
SESSION_COOKIE_AGE = 43200

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.humanize",  # allauth's session list prints relative times
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_htmx",
    "allauth",
    "allauth.account",
    "allauth.mfa",
    "allauth.usersessions",
    "rssphaser.core",
    "rssphaser.accounts",
    "rssphaser.filtering",
    "rssphaser.sources",
    "rssphaser.articles",
    "rssphaser.feeds",
    "rssphaser.library",
    "rssphaser.digests",
    "rssphaser.legacy_v1",
    "rssphaser.loadtest",
]

MIDDLEWARE = [
    # First, so that responses returned early (redirects, static files) carry its header too.
    "rssphaser.core.middleware.NoIndexMiddleware",
    "rssphaser.core.logging.RequestIdMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    # After AccountMiddleware, as allauth documents; it records each session's activity.
    "allauth.usersessions.middleware.UserSessionsMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    # After AccountMiddleware and last: it reads request.htmx, and the middleware above still
    # add their headers to its redirects.
    "rssphaser.accounts.second_factor.RequireSecondFactorMiddleware",
]

SECURE_CSP = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF],
    "style-src": [CSP.SELF],
    "img-src": [CSP.SELF, "data:"],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
    "base-uri": [CSP.NONE],
    "object-src": [CSP.NONE],
}

ROOT_URLCONF = "rssphaser.urls"
WSGI_APPLICATION = "rssphaser.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "rssphaser" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "rssphaser.core.context.site",
            ],
        },
    },
]

if DJANGO_BUILD:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
else:
    DATABASES = database_config(env)
    if not DEBUG:
        refuse_example("DB_PASSWORD", DATABASES["default"].get("PASSWORD"), EXAMPLE_DB_PASSWORDS)
    DATABASES.update(v1_database_config(env))
# Sends the v1 models to the "v1" alias, read-only, and keeps them out of every migration.
DATABASE_ROUTERS = ["rssphaser.legacy_v1.router.V1Router"]

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "rssphaser_cache",
    }
}

AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
ACCOUNT_LOGIN_METHODS = {"username", "email"}
ACCOUNT_SIGNUP_FIELDS = ["email*", "username*", "password1*", "password2*"]
ACCOUNT_ADAPTER = "rssphaser.accounts.adapter.AccountAdapter"
# Not "mandatory": it would hold back everyone whose address has no verified row, which is
# every user created before email verification existed. A changed address is confirmed anyway:
# ACCOUNT_CHANGE_EMAIL keeps the old address until the new one's link is opened.
ACCOUNT_EMAIL_VERIFICATION = "none"
ACCOUNT_CHANGE_EMAIL = True
# Tells the old address when it is replaced, and sends the other security notices allauth has.
ACCOUNT_EMAIL_NOTIFICATIONS = True
ACCOUNT_UNIQUE_EMAIL = True
# allauth merges these over its own limits for the other actions. Failed sign-ins: 10 a minute
# per address and 5 per 5 minutes per login name; reset requests: 20 a minute per address and 5
# a minute per email address. login_failed deliberately equals allauth's own default; it is
# written out so the limit is visible here.
ACCOUNT_RATE_LIMITS = {"login_failed": "10/m/ip,5/5m/key", "reset_password": "20/m/ip,5/m/key"}
ACCOUNT_LOGOUT_ON_GET = False
# allauth would derive the name in subjects and mail bodies from the request's Host header.
ACCOUNT_EMAIL_SUBJECT_PREFIX = "[RSSPhaser] "
# Invitation and password-reset links stay valid for 3 days.
PASSWORD_RESET_TIMEOUT = 259200
# Second factor: an authenticator app (TOTP) with 10 recovery codes. Administrators must have
# one (rssphaser.accounts.second_factor); InstanceSettings.require_second_factor extends that to
# everyone.
MFA_SUPPORTED_TYPES = ["totp", "recovery_codes"]
MFA_TOTP_ISSUER = "RSSPhaser"
# allauth refuses a second factor while an address is unverified, to stop someone who signed
# up with another person's address from locking them out. Sign-up is closed here, and that
# refusal would leave an administrator unable to meet the rule.
MFA_ALLOW_UNVERIFIED_EMAIL = True
# The session list at /accounts/sessions/ shows when each session was last seen.
USERSESSIONS_TRACK_ACTIVITY = True
LOGIN_URL = "account_login"
LOGIN_REDIRECT_URL = "/"

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
    "rssphaser.accounts.hashers.V1BCryptPasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

MAILERS = mailers_config(env, DEBUG)
EMAIL_CONFIGURED = bool(env.str("EMAIL_HOST"))
DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", "rssphaser@localhost")

# Where the backup job leaves its last-success and last-failure files; empty means no backups.
BACKUP_STATUS_DIR = env.str("BACKUP_STATUS_DIR", "")

LANGUAGE_CODE = "en"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
LOCALE_PATHS = [BASE_DIR / "rssphaser" / "locale"]

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "rssphaser" / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "whitenoise.storage.CompressedManifestStaticFilesStorage"
            if env.bool("STATIC_MANIFEST", True)
            else "django.contrib.staticfiles.storage.StaticFilesStorage"
        )
    },
}

LOG_FORMATTERS = {
    "json": "rssphaser.core.logging.JsonFormatter",
    "text": "rssphaser.core.logging.TextFormatter",
}
LOG_FORMAT = env.str("LOG_FORMAT", "json")
if LOG_FORMAT not in LOG_FORMATTERS:
    raise ImproperlyConfigured(f"LOG_FORMAT must be json or text, not {LOG_FORMAT!r}")

# Feed tokens appear in the path of every logged 404: the filter and the formatter both hide them.
# ADMINS must stay unset: Django's mail_admins handler would email records without this redaction.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"redact_feed_token": {"()": "rssphaser.core.logging.RedactTokenFilter"}},
    "formatters": {"default": {"()": LOG_FORMATTERS[LOG_FORMAT]}},
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "default",
            "filters": ["redact_feed_token"],
        }
    },
    "loggers": {
        # Django gives runserver's logger its own handler; send it through ours.
        "django.server": {"handlers": ["console"], "propagate": False},
    },
    "root": {"handlers": ["console"], "level": env.str("LOG_LEVEL", "INFO")},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
AUTH_USER_MODEL = "accounts.User"
