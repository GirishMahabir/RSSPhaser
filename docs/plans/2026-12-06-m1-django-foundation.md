# M1 — Django Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A runnable v2 skeleton: environment-driven Django 6.1 settings, custom users with automatic personal workspaces, a first-boot administrator, allauth sign-in with sign-up closed, the base layout and design system under a strict Content Security Policy (CSP), health endpoints, a compose stack, CI on MariaDB and PostgreSQL, community and decision documents, and clickable mockups for the maintainer's sign-off.

**Architecture:** A new package `rssphaser/` at the repository root holds the Django project and its apps (`rssphaser.core`, `rssphaser.accounts`). v1's `app/` package and root files stay untouched until M4. v2 runs from `compose.v2.yml` and `Dockerfile.v2`, side by side with v1, until the production switch-over; promoting them to the root names is a separate change after it (design §15, ruling 2). Every view showing workspace data lives under `/w/<slug>/` and passes `workspace_role_or_404`.

**Tech Stack:** Django 6.1.4, django-allauth 65.23.1, django-htmx 1.29.0, htmx 2.0.11 (vendored), WhiteNoise 6.12.0, gunicorn 27.0.1, mysqlclient 2.3.2, psycopg[binary] 3.3.9, bcrypt 5.1.0. Development: pytest 9.2.0, pytest-django 4.14.0, ruff 0.17.6, uv 0.13.13 (lock files only), pip-audit 2.10.1, playwright 1.65.3. Image on Python 3.15 (final releases 3.15.0 to 3.15.2 are listed in uv 0.13.13's catalog); CI on Python 3.12 and 3.15.

**Spec:** `docs/V2_DESIGN.md` §2, §3.1–3.3, §3.7, §4, §6, §7, §9, §10 (M1).

## Global Constraints

- Django `6.1.x`; `AUTH_USER_MODEL = "accounts.User"` from the first migration.
- ORM only, no raw SQL. Tests pass on MariaDB 11.4 and PostgreSQL 16 in CI; SQLite is for local runs only.
- Settings come only from environment variables. Any secret may instead come from a file named in `<NAME>_FILE`; setting both is an error.
- Start-up refuses a missing, short (under 50 characters) or example `SECRET_KEY`, and an example `DB_PASSWORD`, unless `DJANGO_BUILD=1`.
- v1 variable names where they apply: `SECRET_KEY`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `ADMIN_USER`, `ADMIN_PASSWORD_HASH`.
- `PUBLIC_BASE_URL` is required unless `DEBUG=1` or `DJANGO_BUILD=1`.
- Sessions in the database, `SESSION_COOKIE_AGE = 43200` (12 hours). Cache `django.core.cache.backends.db.DatabaseCache`, table `rssphaser_cache`.
- `PASSWORD_HASHERS` = Django's default list with `"django.contrib.auth.hashers.BCryptPasswordHasher"` appended.
- Strict CSP through `django.middleware.csp.ContentSecurityPolicyMiddleware`; no inline `<script>`, `<style>` or `style=` in project templates.
- Sign-up closed: the allauth adapter's `is_open_for_signup()` returns `False`.
- Uniqueness of text that people type uses a normalized (case-folded) key column, never database collation.
- User-facing strings go through `{% translate %}` / `gettext`.
- Workspace pages answer 404, never 403, to non-members.
- No personal contact details (emails, phone numbers) in any committed file.

## Review Focus

1. A user created outside the service (Django admin form, `createsuperuser`, allauth) still gets exactly one personal workspace → Task 3 `test_every_creation_path_gets_one_personal_workspace`.
2. Usernames that slugify to nothing or collide ("Ann" and "ann", "!!!") still yield unique, non-empty workspace slugs → Task 3 `test_slug_fallback_and_collisions`.
3. `bootstrap_admin` run again after the password variables changed must not touch the existing administrator → Task 4 `test_second_run_changes_nothing`.
4. Two accounts whose emails differ only by letter case are rejected by the database → Task 3 `test_email_key_is_case_insensitive_unique`.
5. Templates rendered with `DEBUG=False` and no collected static manifest must not crash tests → `STATIC_MANIFEST=0` in test defaults (Task 1) and storage switch (Task 2); the compose smoke test (Task 7) exercises the real manifest.

---

### Task 1: Project skeleton and tooling

**Files:**
- Create: `pyproject.toml`, `requirements/base.in`, `requirements/base.txt`, `requirements/dev.in`, `requirements/dev.txt`
- Create: `manage.py`, `rssphaser/__init__.py`, `rssphaser/settings.py` (minimal; completed in Task 2), `rssphaser/urls.py`, `rssphaser/wsgi.py`
- Create: `rssphaser/core/__init__.py`, `rssphaser/core/apps.py`, `rssphaser/core/tests/__init__.py`, `rssphaser/core/tests/test_smoke.py`
- Modify: `conftest.py` (root, created in M0) — test environment defaults
- Modify: `.gitignore` — add `staticfiles/`, `.venv/`, `*.sqlite3`

**Interfaces:**
- Produces: importable `rssphaser.settings`; `pytest` collects v2 tests from `rssphaser/` only; root `conftest.py` sets, with `os.environ.setdefault`, `SECRET_KEY` (a fixed 64-character test value), `DB_ENGINE=sqlite`, `PUBLIC_BASE_URL=http://testserver`, `STATIC_MANIFEST=0`.

- [ ] **Step 1:** Write `requirements/base.in` (one pin per line): `Django==6.1.4`, `django-allauth==65.23.1`, `django-htmx==1.29.0`, `whitenoise==6.12.0`, `gunicorn==27.0.1`, `mysqlclient==2.3.2`, `psycopg[binary]==3.3.9`, `bcrypt==5.1.0`. Write `requirements/dev.in`: `-r base.in`, `pytest==9.2.0`, `pytest-django==4.14.0`, `ruff==0.17.6`, `pip-audit==2.10.1`, `playwright==1.65.3`.
- [ ] **Step 2:** Lock with hashes for every supported Python version:
  `python -m uv pip compile --universal --python-version 3.12 --generate-hashes requirements/base.in -o requirements/base.txt`
  `python -m uv pip compile --universal --python-version 3.12 --generate-hashes -c requirements/base.txt requirements/dev.in -o requirements/dev.txt`
  Expected: both files contain `--hash=sha256:` lines; `grep -c '^django==6.1.4' requirements/base.txt` → `1`.
- [ ] **Step 3:** Write `pyproject.toml` with tool configuration only: ruff (`line-length = 100`, `target-version = "py312"`, lint `select = ["E", "F", "I", "B", "UP", "DJ", "S"]`, per-file ignores `"**/tests/**" = ["S101", "S105", "S106"]`, `extend-exclude = ["app", "tests", "wsgi.py", "scheduler_main.py", "gen_password_hash.py", "docs"]`) and pytest (`DJANGO_SETTINGS_MODULE = "rssphaser.settings"`, `testpaths = ["rssphaser"]`, `addopts = "-q"`).
- [ ] **Step 4: Write the failing test** `rssphaser/core/tests/test_smoke.py`:

```python
from django.core.management import call_command


def test_system_check_passes():
    call_command("check")
```

- [ ] **Step 5:** Run `pytest` → FAIL (no project yet).
- [ ] **Step 6:** Create `manage.py`, `rssphaser/settings.py` (minimal: `SECRET_KEY` and database from the environment defaults, `INSTALLED_APPS` with Django contrib apps and `rssphaser.core`), `rssphaser/urls.py` (admin only), `rssphaser/wsgi.py`, `rssphaser/core/apps.py` (`name = "rssphaser.core"`, `label = "core"`), and the test defaults in root `conftest.py`.
- [ ] **Step 7:** `pip install --require-hashes -r requirements/dev.txt && pytest && ruff check . && ruff format --check .` → all pass.
- [ ] **Step 8:** Commit: `git commit -m "Add v2 Django project skeleton, locked dependencies and tooling"`.

### Task 2: Environment-driven settings

**Files:**
- Create: `rssphaser/core/env.py`, `rssphaser/core/tests/test_env.py`, `rssphaser/core/tests/test_settings_guard.py`
- Modify: `rssphaser/settings.py` (complete)

**Interfaces:**
- Produces, in `rssphaser/core/env.py`:
  - `class Env` built as `Env(environ: Mapping[str, str] | None = None)` (defaults to `os.environ`), with `.str(name, default=None) -> str | None`, `.bool(name, default: bool) -> bool` (accepts 1/0, true/false, yes/no, on/off; anything else raises `ImproperlyConfigured`), `.int(name, default: int) -> int`, `.list(name, default: list[str]) -> list[str]` (comma-separated, trimmed, empties dropped), `.secret(name, default=None) -> str | None` (value of `name`, or contents of the file named by `name_FILE` with one trailing newline stripped; both set raises `ImproperlyConfigured`).
  - `EXAMPLE_SECRET_KEYS = frozenset({"please-change-me-to-a-long-random-string", "replace-me-with-python-secrets-token-urlsafe-50"})` (the second value is the placeholder Task 7 puts in `.env.v2.example`).
  - `EXAMPLE_DB_PASSWORDS = frozenset({"rssphaser_password", "change-this-database-password"})`.
  - `validate_secret_key(value: str | None) -> str` and `refuse_example(name: str, value: str | None, examples: frozenset[str]) -> None`, both raising `ImproperlyConfigured`.
  - `database_config(env: Env) -> dict` returning `{"default": {...}}`. `DB_ENGINE` is `mariadb` (default), `postgresql` or `sqlite`. mariadb → `ENGINE "django.db.backends.mysql"`, `OPTIONS {"charset": "utf8mb4"}`, default `PORT "3306"`; postgresql → `ENGINE "django.db.backends.postgresql"`, default `PORT "5432"`; both read `DB_NAME`, `DB_USER`, `DB_PASSWORD` (via `.secret`), `DB_HOST`, `DB_PORT` and set `CONN_MAX_AGE 60`, `CONN_HEALTH_CHECKS True`; sqlite → `NAME` from `DB_NAME`, default `"db.sqlite3"`. Any other engine raises `ImproperlyConfigured`.
  - `mailers_config(env: Env, debug: bool) -> dict` returning `{"default": ..., "digests": ...}`. When `EMAIL_HOST` is set, both use `"django.core.mail.backends.smtp.EmailBackend"` with `OPTIONS {"host", "port" (default 587), "username" (EMAIL_HOST_USER), "password" (EMAIL_HOST_PASSWORD via .secret), "use_tls" (default True), "use_ssl" (default False), "timeout": 10}`. Otherwise both use `"django.core.mail.backends.console.EmailBackend"` when `debug`, else `"django.core.mail.backends.dummy.EmailBackend"`.
  - `public_url_parts(url: str) -> tuple[str, str, bool]` returning `(origin, host, is_https)`; a value without scheme or host raises `ImproperlyConfigured`.

- [ ] **Step 1: Write the failing tests** in `rssphaser/core/tests/test_env.py`:

```python
import pytest
from django.core.exceptions import ImproperlyConfigured

from rssphaser.core.env import (
    EXAMPLE_SECRET_KEYS, Env, database_config, mailers_config, public_url_parts, validate_secret_key,
)


def test_bool_accepts_common_spellings_and_rejects_others():
    assert Env({"X": "yes"}).bool("X", False) is True
    assert Env({"X": "0"}).bool("X", True) is False
    assert Env({}).bool("X", True) is True
    with pytest.raises(ImproperlyConfigured):
        Env({"X": "maybe"}).bool("X", False)


def test_secret_reads_file_and_strips_newline(tmp_path):
    f = tmp_path / "s"
    f.write_text("abc\n")
    assert Env({"S_FILE": str(f)}).secret("S") == "abc"


def test_secret_set_twice_is_an_error(tmp_path):
    f = tmp_path / "s"
    f.write_text("abc")
    with pytest.raises(ImproperlyConfigured):
        Env({"S": "x", "S_FILE": str(f)}).secret("S")


@pytest.mark.parametrize("value", [None, "", "x" * 49, *sorted(EXAMPLE_SECRET_KEYS)])
def test_validate_secret_key_rejects(value):
    with pytest.raises(ImproperlyConfigured):
        validate_secret_key(value)


def test_validate_secret_key_accepts_long_value():
    assert validate_secret_key("k" * 50) == "k" * 50


def test_database_config_mariadb_defaults():
    cfg = database_config(Env({"DB_HOST": "db", "DB_NAME": "n", "DB_USER": "u", "DB_PASSWORD": "p"}))["default"]
    assert cfg["ENGINE"] == "django.db.backends.mysql"
    assert cfg["OPTIONS"] == {"charset": "utf8mb4"}
    assert cfg["PORT"] == "3306"
    assert cfg["CONN_HEALTH_CHECKS"] is True


def test_database_config_postgresql_port():
    cfg = database_config(Env({"DB_ENGINE": "postgresql", "DB_NAME": "n"}))["default"]
    assert cfg["ENGINE"] == "django.db.backends.postgresql"
    assert cfg["PORT"] == "5432"


def test_database_config_rejects_unknown_engine():
    with pytest.raises(ImproperlyConfigured):
        database_config(Env({"DB_ENGINE": "oracle"}))


def test_mailers_without_host():
    assert mailers_config(Env({}), debug=True)["default"]["BACKEND"].endswith("console.EmailBackend")
    assert mailers_config(Env({}), debug=False)["digests"]["BACKEND"].endswith("dummy.EmailBackend")


def test_mailers_with_host():
    opts = mailers_config(Env({"EMAIL_HOST": "smtp.example.org"}), debug=False)["default"]["OPTIONS"]
    assert opts["host"] == "smtp.example.org"
    assert opts["port"] == 587
    assert opts["use_tls"] is True


def test_public_url_parts():
    assert public_url_parts("https://news.example.org/") == ("https://news.example.org", "news.example.org", True)
    with pytest.raises(ImproperlyConfigured):
        public_url_parts("news.example.org")
```

  And in `rssphaser/core/tests/test_settings_guard.py`, two subprocess tests (each runs `python -c "import django; django.setup()"` with `DJANGO_SETTINGS_MODULE=rssphaser.settings` and an explicit environment):
  - `test_example_secret_key_refuses_to_start`: `SECRET_KEY=please-change-me-to-a-long-random-string` → non-zero exit, `"SECRET_KEY"` in stderr.
  - `test_build_mode_needs_no_configuration`: only `DJANGO_BUILD=1` (plus `PATH`) → exit code 0.
- [ ] **Step 2:** Run `pytest rssphaser/core/tests/test_env.py rssphaser/core/tests/test_settings_guard.py` → FAIL (module missing).
- [ ] **Step 3:** Implement `rssphaser/core/env.py`.
- [ ] **Step 4:** Complete `rssphaser/settings.py` with these exact values:
  - `env = Env()`; `DJANGO_BUILD = env.bool("DJANGO_BUILD", False)`; `DEBUG = env.bool("DEBUG", False)`.
  - `SECRET_KEY` = `secrets.token_urlsafe(50)` in build mode, else `validate_secret_key(env.secret("SECRET_KEY"))`; `SECRET_KEY_FALLBACKS = env.list("SECRET_KEY_FALLBACKS", [])`.
  - `PUBLIC_BASE_URL` = `env.str("PUBLIC_BASE_URL")`, defaulting to `"http://localhost:8000"` only when `DEBUG` or build mode, else `ImproperlyConfigured`; `(PUBLIC_ORIGIN, PUBLIC_HOST, PUBLIC_IS_HTTPS) = public_url_parts(PUBLIC_BASE_URL)`.
  - `ALLOWED_HOSTS = [PUBLIC_HOST, "localhost", "127.0.0.1", *env.list("ALLOWED_HOSTS_EXTRA", [])]`; `CSRF_TRUSTED_ORIGINS = [PUBLIC_ORIGIN]`.
  - `SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = PUBLIC_IS_HTTPS`; `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")` when `env.bool("TRUST_PROXY_HEADERS", True)`; `SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", 31536000 if PUBLIC_IS_HTTPS else 0)`; `SESSION_COOKIE_AGE = 43200`.
  - `DATABASES = database_config(env)` (build mode: SQLite in memory); `refuse_example("DB_PASSWORD", DATABASES["default"].get("PASSWORD"), EXAMPLE_DB_PASSWORDS)` outside `DEBUG` and build mode.
  - `CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "rssphaser_cache"}}`.
  - `PASSWORD_HASHERS`: Django's default four plus `"django.contrib.auth.hashers.BCryptPasswordHasher"` appended. `AUTH_PASSWORD_VALIDATORS`: user-attribute similarity, minimum length (`min_length` 12), common password, numeric password.
  - `MAILERS = mailers_config(env, DEBUG)`; `EMAIL_CONFIGURED = bool(env.str("EMAIL_HOST"))`; `DEFAULT_FROM_EMAIL = env.str("DEFAULT_FROM_EMAIL", "rssphaser@localhost")`.
  - `LANGUAGE_CODE = "en"`, `TIME_ZONE = "UTC"`, `USE_I18N = True`, `USE_TZ = True`, `LOCALE_PATHS = [BASE_DIR / "rssphaser" / "locale"]`.
  - `STATIC_URL = "static/"`, `STATIC_ROOT = BASE_DIR / "staticfiles"`; `STORAGES["staticfiles"]["BACKEND"]` = `"whitenoise.storage.CompressedManifestStaticFilesStorage"` when `env.bool("STATIC_MANIFEST", True)`, else `"django.contrib.staticfiles.storage.StaticFilesStorage"`.
  - `MIDDLEWARE` (in order): `SecurityMiddleware`, `whitenoise.middleware.WhiteNoiseMiddleware`, `SessionMiddleware`, `CommonMiddleware`, `CsrfViewMiddleware`, `AuthenticationMiddleware`, `MessageMiddleware`, `XFrameOptionsMiddleware`, `django.middleware.csp.ContentSecurityPolicyMiddleware`, `django_htmx.middleware.HtmxMiddleware`.
  - `SECURE_CSP = {"default-src": [CSP.SELF], "script-src": [CSP.SELF], "style-src": [CSP.SELF], "img-src": [CSP.SELF, "data:"], "form-action": [CSP.SELF], "frame-ancestors": [CSP.NONE], "base-uri": [CSP.NONE], "object-src": [CSP.NONE]}` (`from django.utils.csp import CSP`).
  - `TEMPLATES`: `DIRS = [BASE_DIR / "rssphaser" / "templates"]`, `APP_DIRS = True`, context processors request, auth, messages.
  - `LOGGING`: console handler, level from `LOG_LEVEL` (default `INFO`). `DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"`.
- [ ] **Step 5:** Run `pytest` → all pass; `DJANGO_BUILD=1 python manage.py check` → `System check identified no issues`.
- [ ] **Step 6:** Commit: `git commit -m "Configure v2 settings from the environment with start-up guards"`.

### Task 3: Accounts, personal workspaces and the workspace guard

**Files:**
- Create: `rssphaser/accounts/{__init__,apps,models,services,signals,permissions,admin}.py`, `rssphaser/accounts/migrations/0001_initial.py` (generated)
- Create: `rssphaser/accounts/tests/{__init__,test_models,test_services,test_permissions,test_admin}.py`
- Modify: `rssphaser/settings.py` (`INSTALLED_APPS += ["rssphaser.accounts"]`, `AUTH_USER_MODEL = "accounts.User"`)

**Interfaces:**
- Produces, in `rssphaser/accounts/models.py`:
  - `validate_time_zone(value: str) -> None`: `ValidationError` unless `value in zoneinfo.available_timezones()`.
  - `User(AbstractUser)`: `display_name = CharField(max_length=150, blank=True)`; `time_zone = CharField(max_length=64, default="UTC", validators=[validate_time_zone])`; `email_key = CharField(max_length=254, unique=True, null=True, editable=False)`, set in `save()` to `email.strip().casefold()`, or `None` when the email is blank.
  - `Workspace`: `kind` (`TextChoices` `personal`/`team`, `max_length=16`), `name` (`max_length=150`), `slug` (`SlugField(max_length=64, unique=True)`), `personal_owner` (`OneToOneField(User, null=True, blank=True, on_delete=CASCADE, related_name="personal_workspace")`), `created_at` (`auto_now_add`); constraint `CheckConstraint(condition=Q(kind="personal", personal_owner__isnull=False) | Q(kind="team", personal_owner__isnull=True), name="workspace_kind_matches_owner")`.
  - `WorkspaceMember`: `workspace` (FK, `related_name="memberships"`), `user` (FK, `related_name="workspace_memberships"`), `role` (`TextChoices` owner/admin/member, default member), `created_at`; `UniqueConstraint(fields=["workspace", "user"], name="unique_workspace_member")`; module constant `ROLE_RANK = {"member": 1, "admin": 2, "owner": 3}`.
- Produces, in `rssphaser/accounts/services.py`: `unique_workspace_slug(base: str) -> str` (`slugify(base)[:50]`, or `"workspace"` when that is empty; if taken, append `-2`, `-3`, …) and `ensure_personal_workspace(user: User) -> Workspace` (atomic and idempotent; name = `user.display_name or user.username`; creates the owner membership).
- Produces: `signals.py` connects `post_save` for `User` (only when `created`) to `ensure_personal_workspace`, wired in `AccountsConfig.ready()` (`name = "rssphaser.accounts"`, `label = "accounts"`).
- Produces, in `rssphaser/accounts/permissions.py`: `workspace_role_or_404(user, slug: str, minimum: str = "member") -> WorkspaceMember` (with `select_related("workspace")`); anonymous user, non-member or lower rank raises `Http404`.

- [ ] **Step 1: Write the failing tests:**

```python
# test_services.py
def test_every_creation_path_gets_one_personal_workspace(db, monkeypatch):
    User.objects.create_user("alice", password="a-long-password-1")
    User.objects.create_superuser("root", password="a-long-password-2")
    monkeypatch.setenv("DJANGO_SUPERUSER_PASSWORD", "a-long-password-3")
    call_command("createsuperuser", "--noinput", username="carol", email="carol@example.org")
    for name in ("alice", "root", "carol"):
        user = User.objects.get(username=name)
        assert Workspace.objects.filter(personal_owner=user).count() == 1
        assert WorkspaceMember.objects.get(user=user, workspace=user.personal_workspace).role == "owner"


def test_ensure_personal_workspace_is_idempotent(db):
    user = User.objects.create_user("dave")
    assert ensure_personal_workspace(user) == ensure_personal_workspace(user)
    assert Workspace.objects.count() == 1


def test_slug_fallback_and_collisions(db):
    assert User.objects.create_user("Ann").personal_workspace.slug == "ann"
    assert User.objects.create_user("ann").personal_workspace.slug == "ann-2"
    assert User.objects.create_user("!!!").personal_workspace.slug == "workspace"
    assert User.objects.create_user("???").personal_workspace.slug == "workspace-2"

# test_models.py
def test_email_key_is_case_insensitive_unique(db):
    User.objects.create_user("erin", email="Erin@Example.org")
    with pytest.raises(IntegrityError), transaction.atomic():
        User.objects.create_user("erin2", email="erin@example.ORG")


def test_users_without_email_coexist(db):
    User.objects.create_user("f1")
    User.objects.create_user("f2")
    assert set(User.objects.values_list("email_key", flat=True)) == {None}


def test_time_zone_validation():
    validate_time_zone("Europe/Paris")
    with pytest.raises(ValidationError):
        validate_time_zone("Mars/Olympus")


def test_personal_workspace_requires_owner(db):
    with pytest.raises(IntegrityError), transaction.atomic():
        Workspace.objects.create(kind="personal", name="x", slug="x")

# test_permissions.py
def test_workspace_role_or_404(db):
    owner = User.objects.create_user("gina")
    outsider = User.objects.create_user("hank")
    slug = owner.personal_workspace.slug
    assert workspace_role_or_404(owner, slug, "owner").role == "owner"
    for user, minimum in ((outsider, "member"), (AnonymousUser(), "member")):
        with pytest.raises(Http404):
            workspace_role_or_404(user, slug, minimum)
    WorkspaceMember.objects.create(workspace=owner.personal_workspace, user=outsider, role="member")
    with pytest.raises(Http404):
        workspace_role_or_404(outsider, slug, "admin")

# test_admin.py
def test_admin_lists_users_and_workspaces(admin_client):
    assert admin_client.get("/admin/accounts/user/").status_code == 200
    assert admin_client.get("/admin/accounts/workspace/").status_code == 200
```

- [ ] **Step 2:** Run `pytest rssphaser/accounts` → FAIL (app missing).
- [ ] **Step 3:** Implement the models, services, signal, guard and admin (`UserAdmin` subclass adding `display_name` and `time_zone`; `WorkspaceAdmin` with a memberships inline and `kind`/`personal_owner` read-only). Generate the migration: `python manage.py makemigrations accounts`.
- [ ] **Step 4:** Run `pytest` → all pass; `python manage.py makemigrations --check --dry-run` → `No changes detected`.
- [ ] **Step 5:** Commit: `git commit -m "Add custom users, personal workspaces and the workspace access guard"`.

### Task 4: First-boot administrator and sign-in

**Files:**
- Create: `rssphaser/accounts/management/__init__.py`, `rssphaser/accounts/management/commands/__init__.py`, `rssphaser/accounts/management/commands/bootstrap_admin.py`
- Create: `rssphaser/accounts/adapter.py`, `rssphaser/templates/allauth/layouts/base.html`
- Create: `rssphaser/accounts/tests/test_bootstrap_admin.py`, `rssphaser/accounts/tests/test_signin.py`
- Modify: `rssphaser/settings.py`, `rssphaser/urls.py`

**Interfaces:**
- Consumes: `User`, `ensure_personal_workspace` (Task 3) through the `post_save` signal.
- Produces: management command `bootstrap_admin` (no arguments), configured from `ADMIN_USER`, optional `ADMIN_EMAIL`, and exactly one of `ADMIN_PASSWORD_HASH` (bcrypt, prefix `$2a$`, `$2b$` or `$2y$`) or `ADMIN_PASSWORD` / `ADMIN_PASSWORD_FILE`:

  | Situation | Result |
  |---|---|
  | a superuser already exists | prints `Administrator already exists; nothing changed.`, exit 0 |
  | `ADMIN_USER` unset | prints `ADMIN_USER not set; no administrator created.`, exit 0 |
  | hash and password both set, or neither | `CommandError` |
  | hash without a bcrypt prefix | `CommandError` |
  | password fails the validators | `CommandError` listing the messages |
  | otherwise | superuser created (`is_staff`, `is_superuser`); password stored as `"bcrypt$" + hash`, or through `set_password`; prints `Administrator <name> created.` |

- Produces: `rssphaser.accounts.adapter.AccountAdapter(DefaultAccountAdapter)` with `is_open_for_signup(self, request) -> bool` returning `False`.
- Settings added: `INSTALLED_APPS += ["django_htmx", "allauth", "allauth.account"]`; middleware `"allauth.account.middleware.AccountMiddleware"` right after `AuthenticationMiddleware`; `AUTHENTICATION_BACKENDS = ["django.contrib.auth.backends.ModelBackend", "allauth.account.auth_backends.AuthenticationBackend"]`; `ACCOUNT_LOGIN_METHODS = {"username", "email"}`; `ACCOUNT_SIGNUP_FIELDS = ["email*", "username*", "password1*", "password2*"]`; `ACCOUNT_ADAPTER = "rssphaser.accounts.adapter.AccountAdapter"`; `ACCOUNT_EMAIL_VERIFICATION = "none"` (M3 revisits); `ACCOUNT_UNIQUE_EMAIL = True`; `ACCOUNT_LOGOUT_ON_GET = False`; `LOGIN_URL = "account_login"`; `LOGIN_REDIRECT_URL = "/"`. URL: `path("accounts/", include("allauth.urls"))`.
- Template `allauth/layouts/base.html` extends the project's `base.html` and maps allauth's title block into the project's `title` block, so allauth pages use the project layout.

- [ ] **Step 1: Write the failing tests:**

```python
# test_bootstrap_admin.py
def _bcrypt(password):
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=4)).decode()


def test_creates_admin_from_v1_bcrypt_hash(db, monkeypatch):
    hashed = _bcrypt("correct horse battery staple")
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD_HASH", hashed)
    call_command("bootstrap_admin")
    user = User.objects.get(username="admin")
    assert user.is_superuser and user.is_staff
    assert user.password == "bcrypt$" + hashed
    assert authenticate(username="admin", password="correct horse battery staple") == user
    user.refresh_from_db()
    assert user.password.startswith("pbkdf2_sha256$")  # upgraded at first login
    assert user.personal_workspace.kind == "personal"


def test_creates_admin_from_password_file(db, monkeypatch, tmp_path): ...  # ADMIN_PASSWORD_FILE → authenticate works


def test_second_run_changes_nothing(db, monkeypatch, capsys):
    monkeypatch.setenv("ADMIN_USER", "admin")
    monkeypatch.setenv("ADMIN_PASSWORD", "first-long-password")
    call_command("bootstrap_admin")
    stored = User.objects.get(username="admin").password
    monkeypatch.setenv("ADMIN_PASSWORD", "second-long-password")
    call_command("bootstrap_admin")
    assert User.objects.get(username="admin").password == stored
    assert "nothing changed" in capsys.readouterr().out


@pytest.mark.parametrize("env", [
    {"ADMIN_USER": "a", "ADMIN_PASSWORD": "long-enough-password", "ADMIN_PASSWORD_HASH": "$2b$04$x"},
    {"ADMIN_USER": "a"},
    {"ADMIN_USER": "a", "ADMIN_PASSWORD_HASH": "plain-text"},
    {"ADMIN_USER": "a", "ADMIN_PASSWORD": "short"},
])
def test_rejects_bad_configuration(db, monkeypatch, env):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(CommandError):
        call_command("bootstrap_admin")


def test_skips_without_admin_user(db, capsys):
    call_command("bootstrap_admin")
    assert "not set" in capsys.readouterr().out
    assert not User.objects.exists()

# test_signin.py
def test_signin_with_username_and_with_email(client, db): ...  # POST account_login {"login", "password"} → 302 to "/"
def test_signup_is_closed(client, db):
    response = client.get(reverse("account_signup"))
    assert "account/signup_closed.html" in [t.name for t in response.templates]
def test_logout_requires_post(client, db): ...  # GET keeps the session; POST ends it
def test_login_page_uses_project_layout(client, db):
    assert b"/static/css/app.css" in client.get(reverse("account_login")).content
```

  (Fill the `...` bodies with the assertions their comments state.)
- [ ] **Step 2:** Run `pytest rssphaser/accounts` → new tests FAIL.
- [ ] **Step 3:** Implement the command, adapter, settings, URL and layout template.
- [ ] **Step 4:** Run `pytest` → all pass.
- [ ] **Step 5:** Commit: `git commit -m "Add first-boot administrator and allauth sign-in with sign-up closed"`.

### Task 5: Base layout, design system, dashboard and health endpoints

**Files:**
- Create: `rssphaser/templates/base.html`, `rssphaser/templates/404.html`, `rssphaser/templates/500.html`, `rssphaser/templates/core/dashboard.html`
- Create: `rssphaser/static/css/app.css`, `rssphaser/static/vendor/htmx-2.0.11.min.js`, `rssphaser/static/vendor/README.md`
- Create: `rssphaser/core/views.py`, `rssphaser/core/middleware.py`, `rssphaser/core/context.py`, `rssphaser/core/urls.py`
- Create: `rssphaser/core/tests/test_health.py`, `rssphaser/core/tests/test_pages.py`, `rssphaser/core/tests/test_templates.py`, `rssphaser/core/tests/test_browser.py`
- Modify: `rssphaser/settings.py` (append `rssphaser.core.middleware.NoIndexMiddleware` to `MIDDLEWARE`; add context processor `rssphaser.core.context.site`), `rssphaser/urls.py`

**Interfaces:**
- Consumes: `workspace_role_or_404` (Task 3); `User.personal_workspace` (Task 3).
- Produces (URL names in parentheses): `/healthz` (`healthz`): 200, body `ok`, `text/plain`. `/readyz` (`readyz`): 200 `ready` when `connection.ensure_connection()` succeeds and the migration plan to the leaf nodes is empty, else 503 `not ready`, never with error details. `/robots.txt` (`robots_txt`): `User-agent: *\nDisallow: /\n`. `/` (`home`): anonymous → `account_login`; signed in → `workspace_dashboard` for `request.user.personal_workspace.slug`. `/w/<slug:slug>/` (`workspace_dashboard`): `login_required`, `workspace_role_or_404(request.user, slug)`, renders `core/dashboard.html`.
- Produces: `NoIndexMiddleware` setting `X-Robots-Tag: noindex, nofollow` on every response; context processor `site(request) -> dict` returning `site_name="RSSPhaser"` and `user_workspaces` (the signed-in user's memberships; the switcher shows only when there are two or more).
- Layout rules:
  - `app.css` carries over the palette, typography and components of v1 `app/templates/base.html` (lines 7–150), adding visible focus rings, a skip-to-content link, and a layout for screens under 720 px wide where navigation collapses into a `<details>` menu without JavaScript.
  - Sign-out is a POST form.
  - The head loads `<meta name="htmx-config" content='{"includeIndicatorStyles":false,"allowEval":false,"allowScriptTags":false}'>` and `<script src="{% static 'vendor/htmx-2.0.11.min.js' %}" defer></script>`.
- htmx source: `https://registry.npmjs.org/htmx.org/-/htmx.org-2.0.11.tgz`. Verify the tarball against npm integrity `sha512-Thx/WtpeOQqSrqBCw/A1cwGJGg4UrVa3+sW0GmrM3p4gJgO89ecH4qtbnyzDDWFvBTqjnIMCgELTNt636dtamA==` before extracting `package/dist/htmx.min.js`. The vendor README records version, source, license (0BSD) and the SHA-256 of the copied file.
- Dashboard copy: heading "Getting started"; checklist items "Add your first source", "Create a wordlist", "Copy your private feed link", each marked "Coming in the next milestone".

- [ ] **Step 1: Write the failing tests:**

```python
# test_health.py
def test_healthz_ok_without_details(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.content == b"ok"

def test_readyz_ready_when_migrated(client, db):
    assert client.get("/readyz").content == b"ready"

def test_readyz_hides_errors(client, db, monkeypatch):
    def boom():
        raise OperationalError("secret detail")
    monkeypatch.setattr("rssphaser.core.views.connection.ensure_connection", boom)
    r = client.get("/readyz")
    assert r.status_code == 503 and b"secret" not in r.content

def test_robots_txt_disallows_everything(client):
    assert client.get("/robots.txt").content == b"User-agent: *\nDisallow: /\n"

# test_pages.py
def test_every_response_has_noindex(client, db):
    for path in ("/healthz", "/accounts/login/", "/does-not-exist"):
        assert client.get(path)["X-Robots-Tag"] == "noindex, nofollow"

def test_csp_header_is_strict(client, db):
    csp = client.get("/accounts/login/")["Content-Security-Policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "unsafe-inline" not in csp and "unsafe-eval" not in csp

def test_home_redirects(client, db, django_user_model):
    assert client.get("/").url.startswith(reverse("account_login"))
    user = django_user_model.objects.create_user("ivy", password="a-long-password-4")
    client.force_login(user)
    assert client.get("/").url == f"/w/{user.personal_workspace.slug}/"

def test_dashboard_and_isolation(client, db, django_user_model):
    me = django_user_model.objects.create_user("jo")
    other = django_user_model.objects.create_user("kim")
    client.force_login(me)
    assert client.get(f"/w/{me.personal_workspace.slug}/").status_code == 200
    assert client.get(f"/w/{other.personal_workspace.slug}/").status_code == 404

def test_404_uses_project_layout(client, db):
    r = client.get("/does-not-exist")
    assert r.status_code == 404 and b"RSSPhaser" in r.content

# test_templates.py
def test_project_templates_have_no_inline_script_or_style():
    for path in Path("rssphaser/templates").rglob("*.html"):
        text = path.read_text()
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", text), path
        assert "<style" not in text and not re.search(r"\sstyle=", text), path
```

  `test_browser.py` (marked `@pytest.mark.browser`, skipped unless `RUN_BROWSER_TESTS=1`; sets `DJANGO_ALLOW_ASYNC_UNSAFE=true`): using `live_server` and Playwright's sync API, the login page and a signed-in dashboard load at 1280×800 and 390×844 with no console message containing `Content Security Policy`, and `document.documentElement.scrollWidth <= window.innerWidth`. Register the marker in `pyproject.toml`.
- [ ] **Step 2:** Run `pytest rssphaser/core` → new tests FAIL.
- [ ] **Step 3:** Implement the views, middleware, context processor, templates and CSS; vendor htmx as specified.
- [ ] **Step 4:** Run `pytest` → all pass. Then `playwright install chromium && RUN_BROWSER_TESTS=1 pytest -m browser` → pass.
- [ ] **Step 5:** Commit: `git commit -m "Add base layout, design system, dashboard and health endpoints"`.

### Task 6: Community files, decision records and threat model draft

**Files:**
- Create: `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`
- Create: `.github/ISSUE_TEMPLATE/bug_report.yml`, `.github/ISSUE_TEMPLATE/feature_request.yml`, `.github/ISSUE_TEMPLATE/config.yml`, `.github/pull_request_template.md`
- Create: `docs/adr/0001-rewrite-on-django.md`, `docs/adr/0002-personal-workspaces-team-ready.md`, `docs/adr/0003-single-scheduler-database-lease.md`, `docs/adr/0004-literal-keyword-matching.md`, `docs/adr/0005-no-job-queue-yet.md`, `docs/adr/0006-lock-with-uv-install-with-pip.md`
- Create: `docs/security/threat-model.md`
- Modify: `README.md` (new "v2 development" section)

**Interfaces:** none (documentation).

- [ ] **Step 1:** Write the files to these rules:
  - Security reports go through GitHub private vulnerability reporting (the maintainer enables it under the repository's security settings). Code-of-conduct reports go through the same channel. No email addresses.
  - `CODE_OF_CONDUCT.md` adopts the Contributor Covenant, version 2.1, by reference, with its official URL.
  - `CONTRIBUTING.md`: development setup (`pip install --require-hashes -r requirements/dev.txt`, `DEBUG=1 python manage.py runserver`), tests (`pytest`, browser tests), lint (`ruff`), lock updates (Task 1 commands), the definition of done from `docs/V2_DESIGN.md` §9, and "good first issue" labels.
  - Each ADR has Status, Context, Decision and Consequences, at most one page, and cites the design section it records.
  - The threat model lists assets (contact lists, feed tokens, administrator accounts, session cookies), actors, entry points, threats (Server-Side Request Forgery, spam relay through digests, Insecure Direct Object Reference, cross-site scripting through feed content, token leakage, brute force, supply chain), each threat's mitigation with the design section and milestone, and open items.
  - The README section explains how to run v2 locally (`DEBUG=1`, SQLite) and with `compose.v2.yml` (Task 7), and links the design, ADRs and threat model.
- [ ] **Step 2:** Verify every relative link in the new and changed Markdown files resolves (a short script: extract `](path)` targets that are not URLs and `test -e` each) → no missing paths.
- [ ] **Step 3:** Commit: `git commit -m "Add community files, architecture decision records and threat model draft"`.

### Task 7: Container image, compose stack and continuous integration

**Files:**
- Create: `Dockerfile.v2`, `compose.v2.yml`, `.env.v2.example`, `.env.v2.ci`
- Create: `.github/workflows/ci.yml`, `.github/dependabot.yml`
- Modify: `.dockerignore` (add `.venv`, `staticfiles`, `docs`, `tests`, `.github`)

**Interfaces:**
- Consumes: `bootstrap_admin` (Task 4), `/healthz` and `/readyz` (Task 5), `EXAMPLE_SECRET_KEYS` placeholder (Task 2).
- Produces: image entry point `gunicorn rssphaser.wsgi:application --bind 0.0.0.0:8000 --worker-class gthread --workers 3 --threads 4 --access-logfile -`; compose services `db`, `migrate`, `web`.

- [ ] **Step 1:** `Dockerfile.v2`, two stages:
  - `builder`: `FROM python:3.15-slim`; apt `build-essential default-libmysqlclient-dev pkg-config`; `pip install --require-hashes --prefix=/install -r requirements/base.txt` (building `mysqlclient` from its hash-checked source).
  - `runtime`: `FROM python:3.15-slim`; apt `libmariadb3` only (no compiler); `COPY --from=builder /install /usr/local`; `ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1`; copy `manage.py` and `rssphaser/`; `RUN DJANGO_BUILD=1 python manage.py collectstatic --noinput`; user `app` with UID 10001; `USER 10001`; `EXPOSE 8000`; `CMD` as in Interfaces.
- [ ] **Step 2:** `compose.v2.yml` (project name `rssphaser-v2`):
  - `db`: `mariadb:11.4`, `MARIADB_DATABASE`, `MARIADB_USER`, `MARIADB_PASSWORD` from `${DB_NAME:?}`, `${DB_USER:?}`, `${DB_PASSWORD:?}`, `MARIADB_RANDOM_ROOT_PASSWORD: "1"` (the application never needs root); volume `db_data`; health check `healthcheck.sh --connect --innodb_initialized` every 5 s, 30 retries.
  - `migrate`: built from `Dockerfile.v2`, `env_file: .env.v2`, `DB_HOST: db`, command `sh -c "python manage.py migrate --noinput && python manage.py createcachetable && python manage.py bootstrap_admin"`, waits for `db` healthy, `restart: "no"`.
  - `web`: same image and environment, waits for `migrate` (`service_completed_successfully`), ports `"${WEB_BIND:-127.0.0.1}:${WEB_PORT:-8000}:8000"`, health check `python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/healthz', timeout=3).status == 200 else 1)"` every 15 s, `restart: unless-stopped`.
  - Usage line (comment and README): `docker compose --env-file .env.v2 -f compose.v2.yml up -d --build`.
- [ ] **Step 3:** `.env.v2.example`: `SECRET_KEY=replace-me-with-python-secrets-token-urlsafe-50`, `PUBLIC_BASE_URL=https://rssphaser.example.org`, `DB_ENGINE=mariadb`, `DB_NAME=rssphaser_v2`, `DB_USER=rssphaser`, `DB_PASSWORD=change-this-database-password`, `ADMIN_USER=admin`, commented `ADMIN_EMAIL`, `ADMIN_PASSWORD_FILE`, `ADMIN_PASSWORD_HASH`, `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD_FILE`, `DEFAULT_FROM_EMAIL`. Each with a one-line comment; the example values are the ones start-up refuses. `.env.v2.ci`: non-secret CI values (`PUBLIC_BASE_URL=http://127.0.0.1:8000`, a random-looking 64-character `SECRET_KEY` marked "CI only", `DB_ENGINE=mariadb`, `DB_NAME=rssphaser_v2`, `DB_USER=rssphaser`, `DB_PASSWORD=ci-db-password-not-secret`, `ADMIN_USER=admin`, `ADMIN_PASSWORD=ci-admin-password-not-secret`).
- [ ] **Step 4:** `.github/workflows/ci.yml` (`permissions: contents: read`; triggers: push and pull request):
  - `lint`: Python 3.12; `pip install ruff==0.17.6`; `ruff check .`; `ruff format --check .`.
  - `test`: matrix `python: ["3.12", "3.15"]` × `db: [mariadb, postgresql]`; services `mariadb:11.4` (root password `ci-root`, health check as above) and `postgres:16` (`POSTGRES_PASSWORD=ci-root`, `pg_isready`); apt packages for `mysqlclient`; `pip install --require-hashes -r requirements/dev.txt`; environment `DB_ENGINE=${{ matrix.db }}`, `DB_HOST=127.0.0.1`, `DB_NAME=rssphaser`, `DB_USER=root` for MariaDB or `postgres` for PostgreSQL, `DB_PASSWORD=ci-root`; run `python manage.py makemigrations --check --dry-run`, `python manage.py check --deploy --fail-level ERROR` (with `PUBLIC_BASE_URL=https://ci.example.org`), then `pytest`.
  - `browser`: Python 3.15, SQLite, `playwright install --with-deps chromium`, `RUN_BROWSER_TESTS=1 pytest -m browser`.
  - `audit`: `pip install pip-audit==2.10.1`; `pip-audit --require-hashes -r requirements/base.txt`.
  - `compose-smoke`: `cp .env.v2.ci .env.v2`; `docker compose --env-file .env.v2 -f compose.v2.yml up -d --build --wait`; `curl -fsS http://127.0.0.1:8000/healthz` equals `ok`; `/readyz` equals `ready`; `curl -fsSI http://127.0.0.1:8000/accounts/login/` includes `content-security-policy`; the stylesheet linked from the login page returns 200; always run `docker compose --env-file .env.v2 -f compose.v2.yml down -v`.
  - Use `actions/checkout@v4` and `actions/setup-python@v5`; Dependabot proposes newer majors.
- [ ] **Step 5:** `.github/dependabot.yml`: weekly updates for `pip` in `/requirements` and `/`, `github-actions` in `/`, `docker` in `/`.
- [ ] **Step 6:** Verify locally: every YAML file parses (`python -c "import yaml,sys; [yaml.safe_load(open(p)) for p in sys.argv[1:]]" compose.v2.yml .github/workflows/ci.yml .github/dependabot.yml`). The image build and compose run are verified by the `compose-smoke` CI job (no Docker daemon in the authoring environment).
- [ ] **Step 7:** Commit: `git commit -m "Add v2 container image, compose stack and CI"`. Push, then confirm all CI jobs pass: `gh api "repos/GirishMahabir/RSSPhaser/actions/runs?branch=<branch>&per_page=5" --jq '.workflow_runs[] | [.name, .status, .conclusion] | @tsv'`.

### Task 8: Clickable mockups for sign-off

**Files:**
- Create: `docs/mockups/index.html`, `docs/mockups/inbox.html`, `docs/mockups/source.html`, `docs/mockups/wordlist-test.html`, `docs/mockups/collection.html`, `docs/mockups/digest-editor.html`, `docs/mockups/draft-review.html`, `docs/mockups/mockups.css`, `docs/mockups/README.md`

**Interfaces:**
- Consumes: `rssphaser/static/css/app.css` (Task 5), linked as `../../rssphaser/static/css/app.css` so the mockups use the real design system.

- [ ] **Step 1:** Build the seven static pages, without JavaScript, linked to each other, following the sketches and page table in `docs/V2_DESIGN.md` §4:
  - Inbox: unread markers, term chips, filters, bulk bar, preview drawer.
  - Source detail: attached wordlists, "also apply my general list", "keep every item", test result.
  - Wordlist test: include and exclude terms with mode and weight, last-7-days preview.
  - Collection: client notes versus internal comments, share dialog.
  - Digest editor: schedule in words with the next send time, contacts, mode, email preview pane.
  - Draft review: ticked and unticked items, reorder, approve or skip.
  - Use fictional names only (for example "Example Security Wire", "Vendor Advisory Feed", "Acme Corp").
- [ ] **Step 2:** Check with Playwright (scratch script, not committed): every page at 1280×800 and 390×844 renders, every link resolves, and `document.documentElement.scrollWidth <= window.innerWidth`. Review the screenshots.
- [ ] **Step 3:** Commit: `git commit -m "Add clickable v2 mockups for sign-off"`.
- [ ] **Step 4:** Share the mockups with the maintainer for sign-off (a private preview page, or opening `docs/mockups/index.html` from a checkout). The build continues while the maintainer reviews; requested changes are applied afterwards (design §15, ruling 3).

---

## End of M1

- All CI jobs green on the branch; mockups signed off by the maintainer.
- Next: write the M2 plan from `docs/V2_DESIGN.md` (multi-user core).
