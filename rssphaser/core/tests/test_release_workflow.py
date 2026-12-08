"""The release workflow, the image scan and the third-party notices script."""

import importlib.metadata
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
PINNED_BY_SHA = re.compile(r"^[\w.-]+/[\w.-]+@[0-9a-f]{40}$")
VERSION_COMMENT = re.compile(r"# v\d+\.\d+\.\d+\s*$")


@pytest.fixture(scope="module")
def release_text():
    return (REPO_ROOT / ".github/workflows/release.yml").read_text()


@pytest.fixture(scope="module")
def release(release_text):
    return yaml.safe_load(release_text)


def _triggers(workflow):
    # PyYAML reads the bare key `on` as the boolean True.
    return workflow.get("on", workflow.get(True))


def _uses_lines(text):
    return [line.strip() for line in text.splitlines() if "uses:" in line]


def _third_party_uses_lines(text):
    return [line for line in _uses_lines(text) if "uses: actions/" not in line]


def _build_step(release):
    steps = release["jobs"]["image"]["steps"]
    return next(step for step in steps if "build-push-action" in step.get("uses", ""))


def test_release_runs_only_on_v2_tags(release):
    assert _triggers(release) == {"push": {"tags": ["v2.*"]}}


def test_release_permissions_are_minimal(release):
    assert release["permissions"] == {"contents": "read", "packages": "write"}


def test_release_actions_pinned_by_sha(release_text):
    lines = _third_party_uses_lines(release_text)
    assert lines
    for line in lines:
        reference = line.split("uses:")[1].split("#")[0].strip()
        assert PINNED_BY_SHA.match(reference), line
        assert VERSION_COMMENT.search(line), line


def test_ci_scan_action_pinned_by_sha():
    ci_text = (REPO_ROOT / ".github/workflows/ci.yml").read_text()
    scan_lines = [line for line in _uses_lines(ci_text) if "trivy-action" in line]
    assert len(scan_lines) == 1
    assert PINNED_BY_SHA.match(scan_lines[0].split("uses:")[1].split("#")[0].strip())
    assert VERSION_COMMENT.search(scan_lines[0])


def test_release_builds_both_architectures_with_sbom(release):
    with_ = _build_step(release)["with"]
    assert with_["file"] == "Dockerfile.v2"
    assert with_["platforms"] == "linux/amd64,linux/arm64"
    assert with_["push"] is True
    assert with_["sbom"] is True
    assert with_["provenance"] is True


@pytest.mark.parametrize(
    ("ref_name", "expected_tags"),
    [
        ("v2.0.0", "ghcr.io/girishmahabir/rssphaser:v2.0.0,ghcr.io/girishmahabir/rssphaser:latest"),
        ("v2.0.0-beta.1", "ghcr.io/girishmahabir/rssphaser:v2.0.0-beta.1"),
        ("v2.1.0-rc1", "ghcr.io/girishmahabir/rssphaser:v2.1.0-rc1"),
    ],
)
def test_release_tag_step_lowercases_owner_and_tags_latest_only_for_finals(
    release, tmp_path, ref_name, expected_tags
):
    steps = release["jobs"]["image"]["steps"]
    script = next(step["run"] for step in steps if step.get("id") == "image")
    output_file = tmp_path / "github_output"
    environment = {
        "PATH": os.environ["PATH"],
        "GITHUB_REF_NAME": ref_name,
        "GITHUB_REPOSITORY_OWNER": "GirishMahabir",
        "GITHUB_OUTPUT": str(output_file),
    }
    subprocess.run(["bash", "-e", "-c", script], env=environment, check=True)  # noqa: S603, S607
    assert output_file.read_text().splitlines() == [f"tags={expected_tags}"]


def test_ci_scans_the_built_image_for_fixable_critical_findings():
    ci = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text())
    steps = ci["jobs"]["compose-smoke"]["steps"]
    scan = next(step for step in steps if "trivy-action" in step.get("uses", ""))
    assert scan["with"] == {
        "image-ref": "rssphaser-v2:local",
        "severity": "CRITICAL",
        "ignore-unfixed": True,
        "exit-code": "1",
    }
    names = [step.get("name", "") for step in steps]
    assert names.index(scan["name"]) < names.index("Tear down")


def test_notices_list_every_installed_distribution():
    script = REPO_ROOT / "deploy/third_party_notices.py"
    output = subprocess.run(  # noqa: S603 (fixed arguments)
        [sys.executable, "-I", str(script)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    for distribution in importlib.metadata.distributions():
        assert distribution.metadata["Name"] in output


@pytest.fixture(scope="module")
def notices():
    path = REPO_ROOT / "deploy/third_party_notices.py"
    spec = importlib.util.spec_from_file_location("third_party_notices", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_dist_info(site, name, files):
    dist_info = site / f"{name}-1.0.dist-info"
    dist_info.mkdir(parents=True)
    name_line = f"Name: {name}\n" if name else ""
    metadata = f"Metadata-Version: 2.1\n{name_line}Version: 1.0\n"
    (dist_info / "METADATA").write_text(metadata)
    records = []
    for relative, text in files.items():
        target = site / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        records.append(f"{relative},,")
    (dist_info / "RECORD").write_text("\n".join(records))
    return importlib.metadata.PathDistribution(dist_info)


def test_notices_read_only_declared_license_files(notices, tmp_path):
    distribution = _write_dist_info(
        tmp_path,
        "demo",
        {
            "demo-1.0.dist-info/licenses/LICENSE": "declared in licenses",
            "demo-1.0.dist-info/COPYING": "declared beside METADATA",
            "demo/license.txt": "package data, not a declared licence",
            "demo/notice_board.py": "code",
        },
    )
    block = notices.notice_block(distribution)
    assert "declared in licenses" in block
    assert "declared beside METADATA" in block
    assert "package data" not in block
    assert "code" not in block.split("License:")[1]


def test_notices_skip_a_distribution_without_a_name(notices, tmp_path, monkeypatch):
    nameless = _write_dist_info(tmp_path, "", {})
    named = _write_dist_info(tmp_path, "demo", {})
    monkeypatch.setattr(importlib.metadata, "distributions", lambda: [nameless, named])
    assert notices.distinct_distributions() == [named]
