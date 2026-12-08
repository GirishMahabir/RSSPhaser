"""Root conftest: makes the repo root importable and sets v2 test environment defaults.

pytest-django loads settings before this file is imported, so DJANGO_SETTINGS_MODULE is not set
in pyproject.toml. It is defaulted here and Django is set up in pytest_configure instead. The
guarded import keeps the v1 suite (which has no Django installed) working.
"""

import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "rssphaser.settings")
os.environ.setdefault("SECRET_KEY", "test-secret-key-" + "x" * 48)
os.environ.setdefault("DB_ENGINE", "sqlite")
os.environ.setdefault("PUBLIC_BASE_URL", "http://testserver")
os.environ.setdefault("STATIC_MANIFEST", "0")
# Every test leg reads a v1 database from a throwaway in-memory SQLite, whatever DB_ENGINE is.
os.environ.setdefault("V1_DB_NAME", ":memory:")
os.environ.setdefault("V1_DB_ENGINE", "sqlite")


def pytest_configure(config):
    try:
        import django
    except ImportError:
        return
    django.setup()
