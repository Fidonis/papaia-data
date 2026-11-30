"""The CI job `design` runs the vendored kit's design checks and needs no secret (PLT-83).

`pk-conform` comes from the npm package vendored under vendor/papaia-kit/js/,
checked against its SHA-256 in kit-js.lock and unpacked outside node_modules;
the contract files it reads come from the installed wheel. No checkout of the
kit repository, no token.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def _design_job() -> dict[str, Any]:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    job: dict[str, Any] = workflow["jobs"]["design"]
    return job


def test_design_job_runs_make_design_with_node_and_uv() -> None:
    runs = [step["run"].strip() for step in _design_job()["steps"] if "run" in step]
    assert runs[0] == "scripts/ci/install-tools.sh uv node"
    assert "make design" in runs


def test_design_job_uses_no_secret_and_no_other_repository() -> None:
    job = _design_job()
    text = json.dumps(job)
    assert "secrets" not in text
    assert "PAPAIA_KIT_READ_TOKEN" not in text
    assert "GITHUB_TOKEN" not in text
    for step in job["steps"]:
        assert set(step.get("with", {})) <= {"fetch-depth"}, "the job checks out only this repo"


def test_design_scripts_take_the_kit_from_the_vendored_package() -> None:
    tools = (SCRIPTS / "design-tools.sh").read_text(encoding="utf-8")
    check = (SCRIPTS / "design-check.sh").read_text(encoding="utf-8")
    for text in (tools, check):
        assert "git clone" not in text
        assert "papaia-kit.git" not in text
        assert "TOKEN" not in text
    assert "vendor/papaia-kit/js/kit-js.lock" in tools
    assert "sha256" in tools
    assert "npm ci" in tools and "--ignore-scripts" in tools
    # Node strips types only outside node_modules: the package goes to .pk/package.
    assert ".pk/package" in tools
    # The contract files come from the installed wheel (papaia_kit/_data).
    assert '"_data"' in check
    assert "--kit-dir" in check
    assert "ui/design-known.yaml" in check
    assert "ui/a11y-known.yaml" in check


def test_design_check_reads_its_pages_from_the_page_list() -> None:
    check = (SCRIPTS / "design-check.sh").read_text(encoding="utf-8")
    assert "check_design.py" in check
    assert re.search(r"--pages\b", check)
    assert "--themes light,dark" in check


def test_unpacked_tools_are_not_tracked() -> None:
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/.pk/" in ignored
