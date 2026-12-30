"""No release with a pending exception, and a weekly look at the upstream tags.

A release tag is refused while any entry of security/exceptions.yaml lacks the
security officer's countersignature (``signed YYYY-MM-DD``); the milestone gate
keeps accepting pending entries. The weekly run resolves the tag of every
pinned third-party image that has an exception entry and fails when the tag
points to another digest than the pin (docs/images.md). No test here opens a
network connection: the registry index is a recording.
"""

from __future__ import annotations

import datetime
import email.message
import hashlib
import json
import re
import shutil
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest
import scan_gate as sg
import yaml

import release_images as ri

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
PENDING = FIXTURES / "exceptions" / "pending.yaml"
SIGNED = FIXTURES / "exceptions" / "signed.yaml"
# Recorded byte for byte from the registry on 2026-11-27 (Accept: image index):
# the tag after upstream re-published it, the digest the platform core pins.
INDEX = FIXTURES / "registry" / "postgres-16.16.index.json"
# The same tag recorded on 2026-11-25: the rebuild of 2026-11-24, pinned before.
PREVIOUS_INDEX = FIXTURES / "registry" / "postgres-16.16.2026-11-25.index.json"
# The same tag recorded on 2026-12-30: the rebuilt image the add-on pins now.
PINNED_INDEX = FIXTURES / "registry" / "postgres-16.16.2026-12-30.index.json"
SEEDED = "docker.io/library/postgres:16.16@sha256:" + "3" * 64
REBUILT = "sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a"
PREVIOUS = "sha256:07abc3f43c9395b0bdbbab36bc25ddb0e8d83cd4fcafb5fb7d6abe14ff156dd8"
OLD = "sha256:3950ad7c3148ca2175ef1b6c36c9efbf78957ae8fbe8b3a5d7c35af50500382f"
TODAY = datetime.date(2026, 11, 25)


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> None:
        raise AssertionError("no network in the unit tests")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", refuse)


def _tree(tmp_path: Path, exceptions: Path | None) -> Path:
    """A tree with the version files of this one and the given exception file."""
    for rel in (ri.MANIFEST_PATH, ri.PROJECT_PATH, ri.PACKAGE_INIT):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, tmp_path / rel)
    if exceptions is not None:
        (tmp_path / ri.EXCEPTIONS_PATH).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(exceptions, tmp_path / ri.EXCEPTIONS_PATH)
    return tmp_path


def _tag(monkeypatch: pytest.MonkeyPatch, root: Path) -> int:
    monkeypatch.setattr(ri, "REPO_ROOT", root)
    return ri.main(["tag", f"v{ri.release_version(root)}"])


# --- release check (R2) ------------------------------------------------------------


def test_a_pending_entry_stops_the_release_and_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _tag(monkeypatch, _tree(tmp_path, PENDING)) == 1
    err = capsys.readouterr().err
    line = next(line for line in err.splitlines() if "CVE-2026-990011" in line)
    for text in ("libseeded-pending1", SEEDED, "pending"):
        assert text in line, text
    # The signed entry of the same file is not named.
    assert "CVE-2026-990010" not in err


def test_a_release_with_every_entry_signed_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _tag(monkeypatch, _tree(tmp_path, SIGNED)) == 0
    assert capsys.readouterr().err == ""
    assert _tag(monkeypatch, _tree(tmp_path / "none", None)) == 0


def test_an_entry_without_a_countersignature_stops_the_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data = yaml.safe_load(SIGNED.read_text(encoding="utf-8"))
    del data["vulnerabilities"][1]["countersignature"]
    data["vulnerabilities"][0]["countersignature"] = "signed soon"
    own = {
        "id": "CVE-2026-990013",
        "purls": ["pkg:deb/debian/libseeded-own1"],
        "statement": "seeded entry of the own image, never signed",
        "expired_at": "2026-12-31",
    }
    data["vulnerabilities"].append(own)
    root = _tree(tmp_path, None)
    (root / ri.EXCEPTIONS_PATH).parent.mkdir(parents=True)
    (root / ri.EXCEPTIONS_PATH).write_text(yaml.safe_dump(data), encoding="utf-8")
    assert _tag(monkeypatch, root) == 1
    err = capsys.readouterr().err
    for vid in ("CVE-2026-990010", "CVE-2026-990012", "CVE-2026-990013"):
        assert vid in err, vid
    assert "no countersignature" in err
    assert "own image" in err


def test_a_broken_exception_file_stops_the_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path, None)
    (root / ri.EXCEPTIONS_PATH).parent.mkdir(parents=True)
    for text in ("vulnerabilities: [", "vulnerabilities: CVE-2026-1", "- 1\n"):
        (root / ri.EXCEPTIONS_PATH).write_text(text, encoding="utf-8")
        assert _tag(monkeypatch, root) == 1, text


def test_the_unsigned_list_does_not_echo_long_values() -> None:
    entry = {"id": "CVE-2026-1" + "9" * 400, "package": "p" * 400, "countersignature": "pending"}
    (line,) = ri.unsigned_entries({"vulnerabilities": [entry]})
    assert len(line) < 400


def test_a_wrong_tag_is_still_refused_with_every_entry_signed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _tree(tmp_path, SIGNED)
    monkeypatch.setattr(ri, "REPO_ROOT", root)
    assert ri.main(["tag", "v9.9.9"]) == 2


def test_the_milestone_gate_still_accepts_the_pending_entry(tmp_path: Path) -> None:
    data = yaml.safe_load(PENDING.read_text(encoding="utf-8"))
    assert ri.exception_problems(data, TODAY, pinned=[SEEDED]) == []
    findings = [
        {
            "VulnerabilityID": vid,
            "PkgName": package,
            "PkgIdentifier": {"PURL": f"pkg:deb/debian/{package}@1.0-1?arch=amd64"},
            "InstalledVersion": "1.0-1",
            "FixedVersion": "1.0-2",
            "Severity": "HIGH",
        }
        for vid, package in (
            ("CVE-2026-990010", "libseeded-signed1"),
            ("CVE-2026-990011", "libseeded-pending1"),
        )
    ]
    report = {
        "SchemaVersion": 2,
        "ArtifactName": SEEDED,
        "Metadata": {"ImageConfig": {"architecture": "amd64", "os": "linux"}},
        "Results": [{"Target": "x (debian 13.8)", "Vulnerabilities": findings}],
    }
    path = tmp_path / "db.json"
    path.write_text(json.dumps(report), encoding="utf-8")
    outcome = sg.run(
        [sg.Scan("foreign", SEEDED, "linux/amd64", path)],
        data,
        today=TODAY,
        pinned=[SEEDED],
        own=["ghcr.io/fidonis/papaia-data"],
        platforms=("linux/amd64", "linux/arm64"),
    )
    assert outcome.passed, outcome.problems


def test_the_release_paths_run_the_check() -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "images.yml").read_text("utf-8"))
    runs = [str(step.get("run", "")) for step in workflow["jobs"]["release"]["steps"]]
    tag = next(i for i, run in enumerate(runs) if "release_images.py tag" in run)
    assert tag < next(i for i, run in enumerate(runs) if "make image-push" in run)
    makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
    assert "\nimage-push: release-check ##" in makefile
    assert '\t$(IMAGES) tag "v$$($(IMAGES) version)"' in makefile


# --- upstream tags (R1) ------------------------------------------------------------


def _recorded(calls: list[tuple[str, str, str]], body: bytes) -> Any:
    def fetch(host: str, repository: str, tag: str) -> bytes:
        calls.append((host, repository, tag))
        return body

    return fetch


def test_the_recording_is_the_index_of_the_rebuilt_tag() -> None:
    assert "sha256:" + hashlib.sha256(INDEX.read_bytes()).hexdigest() == REBUILT
    assert "sha256:" + hashlib.sha256(PREVIOUS_INDEX.read_bytes()).hexdigest() == PREVIOUS


def _platform_manifests(index: Path) -> dict[str, str]:
    """platform -> digest of the image manifest and of its attestation manifest."""
    manifests = json.loads(index.read_bytes())["manifests"]
    images = {m["digest"]: m["platform"] for m in manifests if m["platform"]["os"] != "unknown"}
    found: dict[str, str] = {}
    for m in manifests:
        annotations = m.get("annotations", {})
        if m["digest"] in images:
            platform = images[m["digest"]]
            key = "/".join(
                part
                for part in (platform["os"], platform["architecture"], platform.get("variant"))
                if part
            )
            found[key] = m["digest"]
        elif annotations.get("vnd.docker.reference.type") == "attestation-manifest":
            platform = images[annotations["vnd.docker.reference.digest"]]
            found[f"{platform['os']}/{platform['architecture']} attestation"] = m["digest"]
    return found


def test_the_re_pin_keeps_the_bytes_of_amd64_and_arm64() -> None:
    # Upstream re-published postgres:16.16 with a rebuilt linux/riscv64 image
    # only; the platforms the add-on supports keep their manifests, so the scan
    # of the previous pin holds for the new one.
    current = _platform_manifests(INDEX)
    previous = _platform_manifests(PREVIOUS_INDEX)
    assert current.keys() == previous.keys()
    for platform in ("linux/amd64", "linux/arm64/v8"):
        assert current[platform] == previous[platform], platform
    changed = {key for key in current if current[key] != previous[key]}
    assert changed == {"linux/riscv64", "linux/riscv64 attestation"}


def test_the_previous_pin_is_reported_as_moved() -> None:
    pinned = f"docker.io/library/postgres:16.16@{PREVIOUS}"
    (problem,) = ri.upstream_drift([pinned], _recorded([], INDEX.read_bytes()))
    for text in ("docker.io/library/postgres:16.16", PREVIOUS, REBUILT, "3 working days"):
        assert text in problem, text


def test_a_moved_tag_fails_and_names_tag_pin_and_current_digest() -> None:
    calls: list[tuple[str, str, str]] = []
    pinned = f"docker.io/library/postgres:16.16@{OLD}"
    problems = ri.upstream_drift([pinned], _recorded(calls, INDEX.read_bytes()))
    assert calls == [("registry-1.docker.io", "library/postgres", "16.16")]
    (problem,) = problems
    for text in ("docker.io/library/postgres:16.16", OLD, REBUILT, "3 working days"):
        assert text in problem, text


def test_an_unmoved_tag_passes() -> None:
    calls: list[tuple[str, str, str]] = []
    pinned = f"docker.io/library/postgres:16.16@{REBUILT}"
    assert ri.upstream_drift([pinned], _recorded(calls, INDEX.read_bytes())) == []
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("name", "where"),
    [
        ("docker.io/library/postgres", ("registry-1.docker.io", "library/postgres")),
        ("postgres", ("registry-1.docker.io", "library/postgres")),
        ("docker.io/bitnami/x", ("registry-1.docker.io", "bitnami/x")),
        ("ghcr.io/org/img", ("ghcr.io", "org/img")),
        ("127.0.0.1:5000/a/b", ("127.0.0.1:5000", "a/b")),
    ],
)
def test_the_registry_of_a_name(name: str, where: tuple[str, str]) -> None:
    assert ri.registry_location(name) == where


def test_only_excepted_pinned_images_are_checked(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(ri, "fetch_index", _recorded(calls, PINNED_INDEX.read_bytes()))
    excepted = ri.excepted_refs(ROOT, ri.load_config(ROOT))
    pinned = ri.foreign_refs(ROOT, ri.load_config(ROOT))
    assert set(excepted) <= set(pinned)
    status = ri.main(["upstream"])
    out = capsys.readouterr().out
    assert status == 0
    assert len(calls) == len(excepted)
    assert f"{len(excepted)} " in out


def test_the_weekly_run_fails_on_a_moved_tag(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pinned = f"docker.io/library/postgres:16.16@{REBUILT}"
    monkeypatch.setattr(ri, "excepted_refs", lambda *_: [pinned])
    moved = INDEX.read_bytes() + b"\n"
    monkeypatch.setattr(ri, "fetch_index", _recorded([], moved))
    assert ri.main(["upstream"]) == 1
    err = capsys.readouterr().err
    for text in ("docker.io/library/postgres:16.16", REBUILT, hashlib.sha256(moved).hexdigest()):
        assert text in err, text


@pytest.mark.parametrize(
    "challenge",
    [
        'Bearer realm="http://auth.example/token",service="s",scope="repository:a/b:pull"',
        'Basic realm="https://auth.example/token"',
        'Bearer service="s"',
        "",
    ],
)
def test_a_challenge_other_than_an_https_bearer_realm_is_refused(challenge: str) -> None:
    with pytest.raises(ri.ImageError, match="challenge"):
        ri.token_url(challenge, "a/b")


def test_the_token_request_asks_for_pull_of_this_repository_only() -> None:
    challenge = (
        'Bearer realm="https://auth.example/token",service="registry.example",'
        'scope="repository:other/repo:push,pull"'
    )
    url = ri.token_url(challenge, "library/postgres")
    assert url.startswith("https://auth.example/token?")
    assert "scope=repository%3Alibrary%2Fpostgres%3Apull" in url
    assert "push" not in url
    assert "service=registry.example" in url


def test_the_workflow_checks_the_tags_weekly_without_secrets() -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "images.yml").read_text("utf-8"))
    on = workflow["on"] if "on" in workflow else workflow[True]
    crons = [entry["cron"] for entry in on["schedule"]]
    weekly = [cron for cron in crons if cron.split()[4] != "*"]
    assert len(weekly) == 1
    job = workflow["jobs"]["upstream"]
    assert weekly[0] in job["if"]
    assert "github.event_name == 'schedule'" in job["if"]
    text = json.dumps(job)
    assert "secrets." not in text
    assert "permissions" not in job or job["permissions"] == {"contents": "read"}
    assert "make image-upstream" in "\n".join(str(s.get("run", "")) for s in job["steps"])
    docs = (ROOT / "docs" / "images.md").read_text(encoding="utf-8")
    assert "3 working days" in docs
    assert "make image-upstream" in docs
    assert "make release-check" in docs


def test_the_index_is_read_anonymously_with_a_pull_token(monkeypatch: pytest.MonkeyPatch) -> None:
    challenge = email.message.Message()
    challenge["WWW-Authenticate"] = (
        'Bearer realm="https://auth.docker.io/token",service="registry.docker.io",'
        'scope="repository:library/postgres:pull"'
    )
    calls: list[tuple[str, dict[str, str]]] = []

    def get(url: str, headers: dict[str, str], limit: int) -> bytes:
        calls.append((url, headers))
        if url.startswith("https://auth.docker.io/"):
            return json.dumps({"token": "seeded.token"}).encode()
        if "Authorization" not in headers:
            raise urllib.error.HTTPError(url, 401, "Unauthorized", challenge, None)
        return INDEX.read_bytes()

    monkeypatch.setattr(ri, "_get", get)
    assert ri.fetch_index("registry-1.docker.io", "library/postgres", "16.16") == INDEX.read_bytes()
    (first, _), (token, token_headers), (_, last) = calls
    assert first == "https://registry-1.docker.io/v2/library/postgres/manifests/16.16"
    assert token.startswith("https://auth.docker.io/token?")
    assert token_headers == {}
    assert last["Authorization"] == "Bearer seeded.token"
    assert "image.index" in last["Accept"]


def test_a_registry_failure_names_the_reference_but_no_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def get(url: str, headers: dict[str, str], limit: int) -> bytes:
        raise urllib.error.HTTPError(url, 404, "Not Found", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(ri, "_get", get)
    with pytest.raises(ri.ImageError, match=r"postgres:16\.16: registry not readable \(404\)"):
        ri.fetch_index("registry-1.docker.io", "library/postgres", "16.16")
    with pytest.raises(ri.ImageError, match="no image reference"):
        ri.fetch_index("registry-1.docker.io", "library/postgres", "16.16/../x")


def test_only_https_is_read() -> None:
    with pytest.raises(ri.ImageError, match="HTTPS"):
        ri._get("http://registry.example/v2/", {}, 10)


# --- the image list of the core ------------------------------------------------------

CORE_LIST = f"""
repos:
  - name: papaia
    images:
      - {{name: postgres, tag: "16.16", digest: "sha256:{"4" * 64}"}}
      - {{name: postgres, tag: "16.16-trixie", digest: "sha256:{"3" * 64}"}}
""".encode()
LISTED = "docker.io/library/postgres:16.16-trixie@sha256:" + "3" * 64


def test_the_core_accepts_a_listed_tag_and_digest_and_an_unlisted_repository() -> None:
    refs = [LISTED, "ghcr.io/org/other:1.2.3@sha256:" + "5" * 64]
    assert ri.core_list_problems(refs, "1.16.0", CORE_LIST) == []


@pytest.mark.parametrize(
    ("ref", "words"),
    [
        (SEEDED, ("1.16.0", "lists this digest as 16.16-trixie")),
        (LISTED.replace("3" * 64, "6" * 64), ("1.16.0", "not this tag and digest")),
        (SEEDED.replace("16.16@", "17.1@"), ("lists this digest as 16.16-trixie",)),
    ],
)
def test_the_core_refuses_another_tag_or_digest(ref: str, words: tuple[str, ...]) -> None:
    (problem,) = ri.core_list_problems([ref], "1.16.0", CORE_LIST)
    assert problem.startswith(ref)
    for word in words:
        assert word in problem, word


@pytest.mark.parametrize("text", [b"", b"repos: []", b"repos: [{name: x}]", b"a: [", b"[1]"])
def test_an_unusable_core_list_is_no_pass(text: bytes) -> None:
    with pytest.raises(ri.ImageError, match="image list of core"):
        ri.core_list_problems([LISTED], "1.16.0", text)


def test_the_core_list_is_the_one_of_the_newest_release(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    def get(url: str, _headers: dict[str, str], _limit: int) -> bytes:
        asked.append(url)
        return b"1.16.0\n" if url.endswith("/VERSION") else CORE_LIST

    monkeypatch.setattr(ri, "_get", get)
    assert ri.fetch_core_list() == ("1.16.0", CORE_LIST)
    assert [url.removeprefix(ri.CORE_FILES) for url in asked] == [
        "/VERSION",
        "/compat/suite-1.16.0.yaml",
    ]
    monkeypatch.setattr(ri, "_get", lambda *_: b"../x")
    with pytest.raises(ri.ImageError, match="VERSION"):
        ri.fetch_core_list()


def test_a_refused_image_stops_the_release(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(ri, "fetch_core_list", lambda: ("1.16.0", CORE_LIST))
    monkeypatch.setattr(ri, "foreign_refs", lambda *_: [SEEDED])
    assert ri.main(["core-list"]) == 1
    assert SEEDED in capsys.readouterr().err
    monkeypatch.setattr(ri, "foreign_refs", lambda *_: [LISTED])
    assert ri.main(["core-list"]) == 0
    recipe = re.search(
        r"^release-check:.*\n((?:\t.*\n)+)", (ROOT / "Makefile").read_text("utf-8"), re.M
    )
    assert recipe is not None
    assert "$(IMAGES) core-list" in recipe[1]
