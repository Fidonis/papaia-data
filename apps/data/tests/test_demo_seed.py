"""Synthetic datasets and metrics of the test stack, seeded over the API (F-D18, OPS-24).

The seeder writes through the REST routes with a person's token, so the rights
check and the audit rows of the service apply to it like to anyone. A second
run changes nothing and writes nothing.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar

import pytest
from definitions_double import MemoryStore
from fastapi.testclient import TestClient
from identity_double import HOLDER, PERSON, PUBLIC, STUDIO, FakeClock, FakeIssuer, wire

from papaia_data import demo
from papaia_data.app import Services, create_app
from papaia_data.health import HealthMonitor

# Content hash of the SQL Server entry of the platform catalog, read by the setup.
ENTRY_HASH = "sha256:" + "5e" * 32


@pytest.fixture
def rows() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def services(
    issuer: FakeIssuer, clock: FakeClock, rows: list[dict[str, Any]], store: MemoryStore
) -> Services:
    async def up() -> bool:
        return True

    return wire(
        HealthMonitor(database=up, identity=up, clock=clock), issuer, audit=rows.append, store=store
    )


@pytest.fixture
def client(services: Services) -> TestClient:
    return TestClient(create_app(services), base_url=PUBLIC, follow_redirects=False)


class ClientApi:
    """The seeder's view of the service, over the test client with one person's token."""

    def __init__(self, client: TestClient, token: str) -> None:
        self.client, self.token = client, token

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        response = self.client.request(
            method, path, json=body, headers={"Authorization": f"Bearer {self.token}"}
        )
        return response.status_code, response.json()


def _api(client: TestClient, issuer: FakeIssuer, roles: list[str]) -> ClientApi:
    return ClientApi(client, issuer.person_token(azp=STUDIO, aud=HOLDER, roles=roles, sub=PERSON))


def test_seed_creates_the_demo_datasets_and_metrics(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]], store: MemoryStore
) -> None:
    report = demo.seed(_api(client, issuer, ["data-author"]), ENTRY_HASH)
    assert [(r.kind, r.id, r.version, r.outcome) for r in report] == [
        ("dataset", "auftraege", 1, "created"),
        ("metric", "auftragswert", 1, "created"),
        ("metric", "auftragsanzahl", 1, "created"),
    ]
    # Two metrics: the inventory of the reference system needs two per module.
    metrics = [v for v in store.versions.values() if v.kind == "metric"]
    assert sorted(m.id for m in metrics) == ["auftragsanzahl", "auftragswert"]
    assert {m.data_class for m in metrics} == {"confidential"}
    assert [(r["operation"], r["result"]) for r in rows] == [
        ("create_dataset", "allowed"),
        ("create_metric", "allowed"),
        ("create_metric", "allowed"),
    ]


def test_seed_is_idempotent(
    client: TestClient, issuer: FakeIssuer, rows: list[dict[str, Any]], store: MemoryStore
) -> None:
    api = _api(client, issuer, ["data-author"])
    demo.seed(api, ENTRY_HASH)
    versions, written = dict(store.versions), len(rows)
    report = demo.seed(api, ENTRY_HASH)
    assert [(r.id, r.version, r.outcome) for r in report] == [
        ("auftraege", 1, "unchanged"),
        ("auftragswert", 1, "unchanged"),
        ("auftragsanzahl", 1, "unchanged"),
    ]
    assert store.versions == versions
    assert len(rows) == written  # nothing written, so no audit row either


def test_seed_brings_a_changed_object_back_as_a_new_version(
    client: TestClient, issuer: FakeIssuer, store: MemoryStore
) -> None:
    api = _api(client, issuer, ["data-author"])
    demo.seed(api, ENTRY_HASH)
    changed = {**demo.METRICS[0][1], "title": "Anders benannt", "base_version": 1}
    assert api.call("POST", "/api/v1/metrics/auftragswert/versions", changed)[0] == 201
    report = demo.seed(api, ENTRY_HASH)
    assert [(r.id, r.version, r.outcome) for r in report] == [
        ("auftraege", 1, "unchanged"),
        ("auftragswert", 3, "updated"),
        ("auftragsanzahl", 1, "unchanged"),
    ]
    assert store.versions[("metric", "auftragswert", 3)].content["title"] == "Auftragswert"


def test_a_refused_seed_stops_and_names_no_content(client: TestClient, issuer: FakeIssuer) -> None:
    with pytest.raises(demo.SeedError) as refused:
        demo.seed(_api(client, issuer, ["data-member"]), ENTRY_HASH)
    assert str(refused.value) == "dataset auftraege: 403 PK-ACCESS-001"
    assert "Aufträge" not in str(refused.value)


def test_demo_content_is_synthetic_and_valid_for_the_model() -> None:
    from papaia_data.definitions import model

    dataset = model.dataset_content(demo.dataset(ENTRY_HASH))
    assert dataset == demo.dataset(ENTRY_HASH)  # already in the stored, normalised form
    assert dataset["source"]["content_hash"] == ENTRY_HASH
    for _, metric in demo.METRICS:
        content = model.metric_content(metric)
        assert content == metric
    # The source names the synthetic table of the SQL Server seed.
    assert dataset["selection"]["object"] == "vertrieb.Auftraege"
    assert "KANARIE" not in json.dumps([dataset, *[m for _, m in demo.METRICS]])


HASH_ARG = ["--content-hash", ENTRY_HASH]


@pytest.mark.parametrize(
    ("argv", "env", "message"),
    [
        (["--url", "http://data.example.invalid", *HASH_ARG], {"DATA_SEED_TOKEN": "x"}, "https"),
        (["--url", "https://data.example.invalid", *HASH_ARG], {}, "DATA_SEED_TOKEN"),
        (["--url", "https://u@data.example.invalid", *HASH_ARG], {"DATA_SEED_TOKEN": "x"}, "https"),
        (
            ["--url", "https://data.example.invalid", "--content-hash", "md5:1"],
            {"DATA_SEED_TOKEN": "x"},
            "content-hash",
        ),
    ],
)
def test_command_refuses_unsafe_settings(
    argv: list[str], env: dict[str, str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert demo.main(argv, env) == 2
    assert message in capsys.readouterr().err


def test_command_seeds_and_reports(
    client: TestClient,
    issuer: FakeIssuer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    token = issuer.person_token(azp=STUDIO, aud=HOLDER, roles=["data-author"], sub=PERSON)
    seen: list[str] = []

    def connect(url: str, given: str) -> ClientApi:
        seen.append(url)
        return ClientApi(client, given)

    monkeypatch.setattr(demo, "HttpApi", connect)
    argv = ["--url", "https://data.example.invalid", *HASH_ARG]
    assert demo.main(argv, {"DATA_SEED_TOKEN": token}) == 0
    out = capsys.readouterr().out
    assert out.splitlines() == [
        "dataset auftraege@1: created",
        "metric auftragswert@1: created",
        "metric auftragsanzahl@1: created",
    ]
    assert token not in out and seen == ["https://data.example.invalid"]
    # A refusal ends with exit 1 and names no token.
    assert demo.main(argv, {"DATA_SEED_TOKEN": "not-a-token"}) == 1
    err = capsys.readouterr().err
    assert err.startswith("seed: dataset auftraege: 401") and "not-a-token" not in err


class _Handler(BaseHTTPRequestHandler):
    seen: ClassVar[list[tuple[str, str, str | None, bytes]]] = []

    def _answer(self, status: int, payload: bytes) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        self.seen.append((self.command, self.path, self.headers.get("Authorization"), body))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:  # noqa: N802 - name given by the base class
        self._answer(404, b'{"code": "PK-ACCESS-001"}')

    def do_POST(self) -> None:  # noqa: N802 - name given by the base class
        if self.path.endswith("/broken"):
            self._answer(502, b"<html>")
        else:
            self._answer(201, b'{"version": 1}')

    def log_message(self, *_: object) -> None:
        return


def test_http_api_sends_the_token_and_reads_json() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        api = demo.HttpApi(f"http://127.0.0.1:{server.server_port}/", "t0ken")
        assert api.call("GET", "/api/v1/datasets/x") == (404, {"code": "PK-ACCESS-001"})
        assert api.call("POST", "/api/v1/datasets", {"id": "x"}) == (201, {"version": 1})
        assert api.call("POST", "/api/v1/broken", {}) == (502, None)
    finally:
        server.shutdown()
        server.server_close()
    first, second, _ = _Handler.seen
    assert first[:3] == ("GET", "/api/v1/datasets/x", "Bearer t0ken")
    assert json.loads(second[3]) == {"id": "x"}
