"""The compose file and CI env file must keep the container hardening and the secrets rules."""

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
APP_SERVICES = ["migrate", "web", "scheduler"]
BOOTSTRAP_VARIABLES = [
    "ADMIN_USER",
    "ADMIN_EMAIL",
    "ADMIN_PASSWORD",
    "ADMIN_PASSWORD_FILE",
    "ADMIN_PASSWORD_HASH",
    "ADMIN_PASSWORD_HASH_FILE",
]
GENERATED_BY_CI = ["SECRET_KEY", "DB_PASSWORD", "ADMIN_PASSWORD"]


@pytest.fixture(scope="module")
def services():
    compose = yaml.safe_load((REPO_ROOT / "compose.v2.yml").read_text())
    return compose["services"]


@pytest.mark.parametrize("name", APP_SERVICES)
def test_app_service_is_hardened(services, name):
    service = services[name]
    assert service["read_only"] is True
    assert service["tmpfs"] == ["/tmp"]  # noqa: S108 (the container path, not a host file)
    assert "no-new-privileges:true" in service["security_opt"]
    assert service["cap_drop"] == ["ALL"]
    assert service["mem_limit"]


@pytest.mark.parametrize("name", ["web", "scheduler"])
def test_long_running_services_blank_the_bootstrap_variables(services, name):
    environment = services[name]["environment"]
    for variable in BOOTSTRAP_VARIABLES:
        assert environment[variable] == ""


def test_migrate_keeps_the_bootstrap_variables_visible(services):
    environment = services["migrate"]["environment"]
    for variable in BOOTSTRAP_VARIABLES:
        assert variable not in environment


def test_ci_env_file_holds_no_generated_secrets():
    names = {
        line.split("=", 1)[0]
        for line in (REPO_ROOT / ".env.v2.ci").read_text().splitlines()
        if "=" in line and not line.startswith("#")
    }
    assert not names & set(GENERATED_BY_CI)


@pytest.mark.parametrize("name", APP_SERVICES)
def test_app_service_limits_processes(services, name):
    assert services[name]["pids_limit"] == 256


def test_backup_service_is_hardened_and_profiled(services):
    backup = services["backup"]
    assert backup["profiles"] == ["backup"]
    assert backup["read_only"] is True
    assert backup["tmpfs"] == ["/tmp"]  # noqa: S108 (the container path, not a host file)
    assert "no-new-privileges:true" in backup["security_opt"]
    assert backup["cap_drop"] == ["ALL"]
    assert backup["mem_limit"]
    assert backup["init"] is True
    assert "MYSQL_PWD" in backup["environment"]
    assert "./deploy/backup.sh:/usr/local/bin/backup.sh:ro" in backup["volumes"]


def test_database_is_limited_but_keeps_its_capabilities(services):
    db = services["db"]
    assert db["mem_limit"] == "1g"
    assert "no-new-privileges:true" in db["security_opt"]
    assert "cap_drop" not in db


@pytest.mark.parametrize("name", ["web", "scheduler"])
def test_long_running_services_read_the_backups_volume_only(services, name):
    assert "backups:/backups:ro" in services[name]["volumes"]
    # Backups are watched only when the operator turns it on in .env.v2; unset means off.
    assert services[name]["environment"]["BACKUP_STATUS_DIR"] == "${BACKUP_STATUS_DIR:-}"


def test_images_are_pinned_by_digest(services):
    assert "@sha256:" in services["db"]["image"]
    assert services["backup"]["image"] == services["db"]["image"]
    from_lines = [
        line
        for line in (REPO_ROOT / "Dockerfile.v2").read_text().splitlines()
        if line.startswith("FROM ")
    ]
    assert from_lines
    assert all("@sha256:" in line for line in from_lines)
