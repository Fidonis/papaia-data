"""The CI pipeline (DAT-31, PLT-38): one workflow that runs on hosted CI and locally.

The workflow keeps to plain `run:` steps in a container pinned by digest, so the
same file runs on a hosted runner and on a local runner without a remote. The
mandatory checks are make targets; CONTRIBUTING.md states the same jobs and
commands as the workflow (DAT-31-A4).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
MAKEFILE = ROOT / "Makefile"
CONTRIBUTING = ROOT / "CONTRIBUTING.md"
INSTALL_TOOLS = ROOT / "scripts" / "ci" / "install-tools.sh"

TOP_LEVEL = {"name", "on", "permissions", "concurrency", "env", "jobs"}
JOB_KEYS = {
    "name",
    "runs-on",
    "needs",
    "env",
    "steps",
    "permissions",
    "timeout-minutes",
    "container",
}
STEP_KEYS = {"name", "id", "if", "run", "shell", "working-directory", "env", "uses", "with"}
RESTORE_OWNER = "make ci-restore-owner"
PINNED_IMAGE = re.compile(r"^[a-z0-9./:_-]+@sha256:[0-9a-f]{64}$")
CHECKOUT = re.compile(r"^actions/checkout@[0-9a-f]{40}$")
MAKE_CALL = re.compile(r"^make ([a-z0-9-]+)(?: [A-Z_]+=[A-Za-z0-9_.]+)*$")
INSTALL_STEP = re.compile(
    r"^scripts/ci/install-tools\.sh(?: (?:uv|shellcheck|hadolint|gitleaks|osv-scanner|node))+$"
)

# Mandatory checks (DAT-31-A1, PLT-38-A1, PLT-40-A2, DAT-34-A1, DAT-34-A2).
REQUIRED_TARGETS = {
    "lint",  # linters, type check, wording, foreign marks, root files, allowlist
    "test",  # unit tests
    "check-licenses-policy",  # shared license policy with seeded violation
    "check-history",  # author, committer, sign-off, co-author, message wording
    "check-commits",  # DCO, rights register, conventional subjects
    "check-static",  # conformance static checks of the kit
    "check-handover",  # digest of the handover schema against its pin (DAT-17-A3)
    "check-injection",  # shared corpus of injected instructions (PLT-60)
    "secrets",  # secret scan over the full history
    "vulns",  # known vulnerabilities of the locked dependencies
    "design",  # design checks of the kit over the pages of ui/pages.yaml (PLT-83)
}
TOOLS = ("UV", "SHELLCHECK", "HADOLINT", "GITLEAKS", "OSV_SCANNER", "NODE")


def _workflow() -> dict[str, Any]:
    data = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    # YAML 1.1 reads the bare key `on` as boolean true.
    if True in data:
        data["on"] = data.pop(True)
    return data


def _jobs() -> dict[str, dict[str, Any]]:
    jobs = _workflow()["jobs"]
    assert isinstance(jobs, dict)
    assert jobs
    return jobs


def _make_targets() -> set[str]:
    text = MAKEFILE.read_text(encoding="utf-8")
    return set(re.findall(r"^([a-z0-9-]+):", text, re.MULTILINE))


def _runs(job: dict[str, Any]) -> list[str]:
    return [step["run"].strip() for step in job["steps"] if "run" in step]


def test_workflow_uses_only_the_portable_subset() -> None:
    raw = WORKFLOW.read_text(encoding="utf-8")
    assert "${{" not in raw, "expressions do not run on the local runner"
    data = _workflow()
    assert set(data) <= TOP_LEVEL
    assert data["permissions"] == {"contents": "read"}
    for job_id, job in _jobs().items():
        assert set(job) <= JOB_KEYS, job_id
        for step in job["steps"]:
            assert set(step) <= STEP_KEYS, (job_id, step)
            if "if" in step:
                # The only condition: the hand-back step runs whatever happened.
                assert step["if"] == "always()", (job_id, step)
                assert step.get("run", "").strip() == RESTORE_OWNER, (job_id, step)
            if "uses" in step:
                assert CHECKOUT.match(step["uses"]), (job_id, step["uses"])
                assert set(step.get("with", {})) <= {"fetch-depth"}
            else:
                assert "with" not in step
                assert "\n" not in step["run"].strip(), "one command per step"


def test_every_job_runs_in_a_pinned_container_with_a_time_limit() -> None:
    for job_id, job in _jobs().items():
        container = job["container"]
        image = container["image"] if isinstance(container, dict) else container
        assert PINNED_IMAGE.match(image), (job_id, image)
        assert 0 < int(job["timeout-minutes"]) <= 60, job_id


def test_every_job_checks_out_full_history_and_installs_the_pinned_tools() -> None:
    for job_id, job in _jobs().items():
        steps = job["steps"]
        assert CHECKOUT.match(steps[0].get("uses", "")), job_id
        assert steps[0]["with"] == {"fetch-depth": 0}, job_id
        assert INSTALL_STEP.match(steps[1].get("run", "").strip()), job_id


def test_jobs_call_existing_make_targets_only() -> None:
    targets = _make_targets()
    for job_id, job in _jobs().items():
        for command in _runs(job):
            if INSTALL_STEP.match(command):
                continue
            match = MAKE_CALL.match(command)
            assert match, (job_id, command)
            assert match.group(1) in targets, (job_id, command)


def test_mandatory_checks_are_in_the_workflow() -> None:
    called = {
        m.group(1)
        for job in _jobs().values()
        for command in _runs(job)
        if (m := MAKE_CALL.match(command))
    }
    assert called >= REQUIRED_TARGETS, sorted(REQUIRED_TARGETS - called)


def test_contributing_states_the_jobs_and_commands_of_the_workflow() -> None:
    text = CONTRIBUTING.read_text(encoding="utf-8")
    section = re.search(
        r"^## Continuous integration\n(.*?)(?=^## )", text, re.MULTILINE | re.DOTALL
    )
    assert section, "CONTRIBUTING.md has no 'Continuous integration' section"
    rows = re.findall(r"^\| `([a-z0-9-]+)` \| (.+?) \|$", section.group(1), re.MULTILINE)
    documented = {job: re.findall(r"`([^`]+)`", commands) for job, commands in rows}
    expected = {
        job_id: [c for c in _runs(job) if not INSTALL_STEP.match(c) and c != RESTORE_OWNER]
        for job_id, job in _jobs().items()
    }
    assert documented == expected


def test_install_tools_pins_version_and_checksum_per_architecture() -> None:
    text = INSTALL_TOOLS.read_text(encoding="utf-8")
    for tool in TOOLS:
        assert re.search(rf"^{tool}_VERSION=\"[0-9][0-9A-Za-z.+-]*\"$", text, re.MULTILINE), tool
        for arch in ("X86_64", "AARCH64"):
            pattern = rf"^{tool}_SHA256_{arch}=\"[0-9a-f]{{64}}\"$"
            assert re.search(pattern, text, re.MULTILINE), (tool, arch)
    assert "sha256sum -c" in text


def test_job_containers_trust_the_checkout() -> None:
    # The checkout belongs to the runner's user while the job container runs as
    # root; without this, git refuses the repository and the file checks fail.
    env = _workflow()["env"]
    count = int(env["GIT_CONFIG_COUNT"])
    pairs = {(env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"]) for i in range(count)}
    assert ("safe.directory", "*") in pairs


def test_every_job_hands_the_checkout_back_whatever_its_outcome() -> None:
    # Root-owned files of a container job would stop the checkout of a later
    # job that runs on the runner itself (images.yml).
    for job_id, job in _jobs().items():
        last = job["steps"][-1]
        assert last.get("if") == "always()", job_id
        assert last.get("run", "").strip() == RESTORE_OWNER, job_id
    assert "ci-restore-owner" in _make_targets()
