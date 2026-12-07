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
