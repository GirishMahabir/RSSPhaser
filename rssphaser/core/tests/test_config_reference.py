"""Every environment variable the code or the compose file reads is shown in .env.v2.example.

The names are collected by reading the files as text, one small pattern per way the files read a
variable. If the code starts reading variables in a new way, add a pattern for it here.
"""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
NAME = r"([A-Z][A-Z0-9_]*)"

# env.str("X", ...), env.secret("X"), env.bool("X", ...) and so on, in settings.py and env.py.
ENV_HELPER_CALL = re.compile(r'\benv\.(?:str|bool|int|list|secret|secret_list)\(\s*"' + NAME)
# Env().int("X", ...): how the scheduler reads FETCH_WORKERS, outside settings.py.
FRESH_ENV_CALL = re.compile(r'\bEnv\(\)\.\w+\(\s*"' + NAME)
# ${X}, ${X:-default} and ${X:?} in compose.v2.yml.
COMPOSE_INTERPOLATION = re.compile(r"\$\{" + NAME)

# Where each pattern is looked for.
SOURCES = (
    ("rssphaser/settings.py", ENV_HELPER_CALL),
    ("rssphaser/core/env.py", ENV_HELPER_CALL),
    ("rssphaser/sources/scheduler.py", FRESH_ENV_CALL),
    ("compose.v2.yml", COMPOSE_INTERPOLATION),
)

# Variables a script sets for one run; an operator never puts them in .env.v2.
SET_BY_A_SCRIPT = {
    # deploy/import-v1.sh generates a new root password for the throwaway v1db container on
    # every run, and compose.v2.yml passes it on as MARIADB_ROOT_PASSWORD.
    "V1_IMPORT_PASSWORD",
}

# `X=` or a commented `# X=` at the start of a line.
DOCUMENTED = re.compile(r"^#?\s*" + NAME + "=", re.MULTILINE)


def names_read():
    names = set()
    for relative_path, pattern in SOURCES:
        text = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
        names.update(pattern.findall(text))
    return names


def names_documented():
    text = (REPO_ROOT / ".env.v2.example").read_text(encoding="utf-8")
    return set(DOCUMENTED.findall(text))


def test_every_pattern_finds_names():
    # A pattern that stops matching would silently weaken the main test below.
    for relative_path, pattern in SOURCES:
        text = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
        assert pattern.findall(text), f"no variable found in {relative_path}"


def test_known_variables_are_found():
    read = names_read()
    assert {"SECRET_KEY", "DB_PASSWORD", "FETCH_WORKERS", "WEB_PORT", "V1_DB_NAME"} <= read


def test_every_variable_read_is_in_the_example_file():
    missing = names_read() - names_documented() - SET_BY_A_SCRIPT
    assert not missing, f"add to .env.v2.example: {sorted(missing)}"


def test_the_exemptions_are_still_needed():
    assert SET_BY_A_SCRIPT <= names_read()
    assert not SET_BY_A_SCRIPT & names_documented()
