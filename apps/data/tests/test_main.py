"""Start of the service: `python -m papaia_data`."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from papaia_data import __main__ as entry
from papaia_data.audit import Outbox

SCHEMA_FILE = Path(__file__).resolve().parents[3] / "schemas" / "data-handover-1.json"

VALID = {
    "DATA_DB_HOST": "data-db",
    "DATA_DB_NAME": "data",
    "DATA_DB_USER": "data",
    "DATA_DB_PASSWORD": "s3cr3t-value-for-tests-only",
    "DATA_DB_SERVICE_PASSWORD": "s3rv1ce-value-for-tests-only",
    "DATA_IDENTITY_URL": "https://auth.example.invalid/realms/papaia",
    "DATA_PUBLIC_URL": "https://data.example.invalid",
}


@pytest.fixture(autouse=True)
def key_paths(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    (tmp_path / "keys").mkdir(mode=0o700)
    (tmp_path / "client-keys").mkdir()
    monkeypatch.setenv("DATA_UI_KEY_FILE", str(tmp_path / "keys" / "papaia-data-ui.pem"))
    monkeypatch.setenv(
        "DATA_UI_JWKS_FILE", str(tmp_path / "client-keys" / "papaia-data-ui.jwks.json")
    )
    monkeypatch.setenv("DATA_CHAIN_KEY_FILE", str(tmp_path / "keys" / "papaia-data.pem"))
    monkeypatch.setenv(
        "DATA_CHAIN_JWKS_FILE", str(tmp_path / "client-keys" / "papaia-data.jwks.json")
    )
    monkeypatch.setenv("DATA_HANDOVER_SCHEMA_FILE", str(SCHEMA_FILE))
    monkeypatch.setenv("DATA_CATALOG_FILE", str(tmp_path / "platform" / "services.json"))
    return tmp_path


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def run(app: object, **options: Any) -> None:
        calls.append({"app": app, **options})

    monkeypatch.setattr(entry.uvicorn, "run", run)
    return calls


def test_serves_on_port_8080_without_access_log(
    monkeypatch: pytest.MonkeyPatch, served: list[dict[str, Any]]
) -> None:
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    assert entry.main() == 0
    (call,) = served
    assert call["port"] == 8080
    assert call["access_log"] is False
    assert call["server_header"] is False
    assert call["proxy_headers"] is False


def test_refuses_to_start_on_an_invalid_value_without_echoing_it(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    served: list[dict[str, Any]],
) -> None:
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("DATA_DB_PASSWORD", "GENERATE_SECRET")
    assert entry.main() == 2
    err = capsys.readouterr().err
    assert "DATA_DB_PASSWORD" in err
    assert "GENERATE_SECRET" not in err
    assert served == []


def test_first_start_creates_the_key_and_publishes_the_public_set(
    monkeypatch: pytest.MonkeyPatch, served: list[dict[str, Any]], key_paths: Path
) -> None:
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    assert entry.main() == 0
    private = key_paths / "keys" / "papaia-data-ui.pem"
    public = key_paths / "client-keys" / "papaia-data-ui.jwks.json"
    assert oct(private.stat().st_mode & 0o777) == "0o600"
    (key,) = json.loads(public.read_text())["keys"]
    assert key["kty"] == "EC"
    assert "d" not in key


def test_refuses_to_start_with_an_unusable_key_without_echoing_it(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    served: list[dict[str, Any]],
    key_paths: Path,
) -> None:
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    private = key_paths / "keys" / "papaia-data-ui.pem"
    private.write_text("secret-looking-garbage")
    os.chmod(private, 0o600)
    assert entry.main() == 2
    err = capsys.readouterr().err
    assert "papaia-data-ui" in err
    assert "secret-looking-garbage" not in err
    assert served == []


def test_starts_with_a_malformed_allow_list_releasing_nobody_without_echoing_it(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    served: list[dict[str, Any]],
    key_paths: Path,
) -> None:
    """Data #2: the core replaces the list at every realm sync; a bad one refuses
    every token until the next, and the service runs on instead of restarting."""
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    allowlist = key_paths / "azp-allowlist.json"
    allowlist.write_text('{"version": 1, "audiences": {"papaia-data": "secret-ish"}}')
    monkeypatch.setenv("DATA_AZP_ALLOWLIST_FILE", str(allowlist))
    with caplog.at_level("WARNING", logger="papaia_data.authz"):
        assert entry.main() == 0
    assert "allow list not usable" in caplog.text
    assert "secret-ish" not in caplog.text
    assert served != []


def test_starts_with_the_allow_list_of_the_core(
    monkeypatch: pytest.MonkeyPatch, served: list[dict[str, Any]], key_paths: Path
) -> None:
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    allowlist = key_paths / "azp-allowlist.json"
    released = {"papaia-data": {"papaia-studio-gateway": ["read"]}}
    allowlist.write_text(json.dumps({"version": 1, "audiences": released}))
    monkeypatch.setenv("DATA_AZP_ALLOWLIST_FILE", str(allowlist))
    assert entry.main() == 0
    assert len(served) == 1


def test_first_start_creates_a_separate_key_for_the_chain_holder(
    monkeypatch: pytest.MonkeyPatch, served: list[dict[str, Any]], key_paths: Path
) -> None:
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    assert entry.main() == 0
    ui = json.loads((key_paths / "client-keys" / "papaia-data-ui.jwks.json").read_text())
    chain = json.loads((key_paths / "client-keys" / "papaia-data.jwks.json").read_text())
    assert oct((key_paths / "keys" / "papaia-data.pem").stat().st_mode & 0o777) == "0o600"
    (ui_key,), (chain_key,) = ui["keys"], chain["keys"]
    assert ui_key["kid"] != chain_key["kid"]
    assert "d" not in chain_key


def test_refuses_to_start_with_an_unusable_chain_key_without_echoing_it(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    served: list[dict[str, Any]],
    key_paths: Path,
) -> None:
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    private = key_paths / "keys" / "papaia-data.pem"
    private.write_text("chain-garbage-value")
    os.chmod(private, 0o600)
    assert entry.main() == 2
    err = capsys.readouterr().err
    assert "papaia-data" in err
    assert "chain-garbage-value" not in err
    assert served == []


def test_every_row_goes_into_the_outbox_of_the_database(
    monkeypatch: pytest.MonkeyPatch, served: list[dict[str, Any]]
) -> None:
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    services = entry.build_services(
        entry.Settings.from_env(os.environ), entry.load_allowlist(Path("/nonexistent"))
    )
    assert isinstance(services.outbox, Outbox)
    assert services.access.trail is services.outbox
    # Without the audit client folder the rows wait.
    assert not services.outbox.delivers


def test_starts_without_the_audit_certificate_and_names_the_missing_files(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    served: list[dict[str, Any]],
    key_paths: Path,
) -> None:
    """Data #5: data-audit-init copies nothing while the core has issued no
    certificate; `data` starts all the same and its rows wait in the outbox."""
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("DATA_AUDIT_CLIENT_DIR", str(key_paths / "audit" / "client"))
    with caplog.at_level("WARNING", logger="papaia_data.audit"):
        assert entry.main() == 0
    assert len(served) == 1
    assert "ca.crt, client.crt, client.key" in caplog.text
    assert "the audit rows wait in the outbox" in caplog.text


def test_starts_with_an_unusable_audit_certificate_without_echoing_it(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
    served: list[dict[str, Any]],
    key_paths: Path,
) -> None:
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    folder = key_paths / "audit"
    folder.mkdir()
    for name in ("client.crt", "client.key", "ca.crt"):
        (folder / name).write_text("not a certificate s3cr3t-pem-body\n")
    monkeypatch.setenv("DATA_AUDIT_CLIENT_DIR", str(folder))
    with caplog.at_level("WARNING", logger="papaia_data.audit"):
        assert entry.main() == 0
    assert len(served) == 1
    assert "cannot be loaded" in caplog.text
    assert "s3cr3t-pem-body" not in caplog.text + capsys.readouterr().err


def test_refuses_to_start_with_an_ingest_address_that_is_not_https(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    served: list[dict[str, Any]],
    key_paths: Path,
) -> None:
    """A mistake of the setup, not a state that heals: the start stops."""
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("DATA_AUDIT_CLIENT_DIR", str(key_paths / "audit"))
    monkeypatch.setenv("DATA_AUDIT_URL", "http://papaia-audit:8443/v1/ingest")
    assert entry.main() == 2
    assert "DATA_AUDIT_URL" in capsys.readouterr().err
    assert served == []


@pytest.mark.parametrize(
    "content", [None, '{"properties": {"contract_version": {"const": "x/2"}}}']
)
def test_refuses_to_start_without_the_handover_schema_of_its_contract_version(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    served: list[dict[str, Any]],
    key_paths: Path,
    content: str | None,
) -> None:
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    schema = key_paths / "data-handover-1.json"
    if content is not None:
        schema.write_text(content)
    monkeypatch.setenv("DATA_HANDOVER_SCHEMA_FILE", str(schema))
    assert entry.main() == 2
    assert "handover schema" in capsys.readouterr().err
    assert served == []


def test_an_unusable_erasure_key_stops_the_start(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key = tmp_path / "erasure-hmac"
    key.write_bytes(b"not hex")
    env = {
        **VALID,
        "DATA_ERASURE_KEY_FILE": str(key),
        "DATA_ERASURE_TARGET_DIR": str(tmp_path),
        "DATA_ERASURE_LOCAL_DIR": str(tmp_path),
    }
    with pytest.raises(SystemExit) as stopped:
        entry._open_journal(entry.Settings.from_env(env))
    assert stopped.value.code == 2
    assert "erasure journal not usable" in capsys.readouterr().err


def test_without_journal_variables_the_service_runs_standalone() -> None:
    assert entry._open_journal(entry.Settings.from_env(VALID)) is None


# --- module action erasure-replay (contract generation 14) ---------------------


def _journal_env(tmp_path: Path) -> dict[str, str]:
    key = tmp_path / "erasure-hmac"
    key.write_text("ab" * 32)
    (tmp_path / "target").mkdir()
    (tmp_path / "local").mkdir()
    return {
        **VALID,
        "DATA_ERASURE_KEY_FILE": str(key),
        "DATA_ERASURE_TARGET_DIR": str(tmp_path / "target"),
        "DATA_ERASURE_LOCAL_DIR": str(tmp_path / "local"),
    }


def test_erasure_replay_runs_with_the_trigger_and_correlation_of_the_core(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for key, value in _journal_env(tmp_path).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("PAPAIA_ERASURE_TRIGGER", "rollback")
    monkeypatch.setenv("PAPAIA_CORRELATION_ID", "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d")
    calls: list[tuple[str, str | None, Path | None]] = []

    async def replay(
        settings: Any,
        journal: Any,
        trigger: str,
        correlation_id: str | None,
        local_dir: Path | None,
    ) -> int:
        assert journal is not None
        calls.append((trigger, correlation_id, local_dir))
        return 0

    monkeypatch.setattr(entry, "_replay", replay)
    assert entry.main(["erasure-replay"]) == 0
    assert calls == [("rollback", "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d", None)]

    # Without a journal at the backup target the core says so; empty counts as unset.
    monkeypatch.setenv("PAPAIA_ERASURE_TARGET", "none")
    assert entry.main(["erasure-replay"]) == 0
    assert calls[-1][2] == tmp_path / "local"
    monkeypatch.setenv("PAPAIA_ERASURE_TARGET", "")
    assert entry.main(["erasure-replay"]) == 0
    assert calls[-1][2] is None
    monkeypatch.setenv("PAPAIA_ERASURE_TARGET", "elsewhere")
    assert entry.main(["erasure-replay"]) == 2
    assert len(calls) == 3


def test_erasure_replay_needs_the_journal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("PAPAIA_ERASURE_TRIGGER", "restore")
    assert entry.main(["erasure-replay"]) == 2
    assert "erasure journal" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["replay"], ["erasure-replay", "--now"], ["serve", "x"]])
def test_unknown_arguments_are_refused(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    for key, value in VALID.items():
        monkeypatch.setenv(key, value)
    assert entry.main(argv) == 2
    assert "usage" in capsys.readouterr().err


def test_an_unusable_lifecycle_certificate_stops_the_start(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    served: list[dict[str, Any]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    for key, value in _journal_env(tmp_path).items():
        monkeypatch.setenv(key, value)
    for name in ("CERT", "KEY", "CA"):
        monkeypatch.setenv(f"DATA_LIFECYCLE_{name}_FILE", str(tmp_path / f"missing-{name.lower()}"))
    assert entry.main() == 2
    assert "lifecycle listener not usable" in capsys.readouterr().err
    assert served == []
