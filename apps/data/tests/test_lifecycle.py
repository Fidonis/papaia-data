"""The start check in the service and the mTLS listener of `POST /internal/lifecycle`.

A module behind its erasure journal accepts no request, reports `down` and is
not ready until the core applies the journal (sicherheit §4.9 (2), BE-16a,
RE-65). Only the core's lifecycle service reaches the action, with a client
certificate of the platform PKI on a listener of its own; the caller is the
certificate's common name, never a header.
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import socket
import ssl
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from fastapi.testclient import TestClient
from identity_double import FakeClock, FakeIssuer, wire
from papaia_kit.erasure import ErasureJournal, ErasureKey, Kind

from papaia_data.app import create_app
from papaia_data.erasure import ErasureState
from papaia_data.health import HealthMonitor
from papaia_data.lifecycle import Listener, TlsFiles, caller_of
from papaia_data.me.journal import JOURNAL_MODULE

PERSON = "3f1c2b4a-5d6e-4f70-8a9b-0c1d2e3f4a5b"
CORRELATION = "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d"


def _journal(tmp_path: Path, rows: list[dict[str, Any]]) -> ErasureJournal:
    target = tmp_path / "backup" / "erasure-journal"
    local = tmp_path / "erasure"
    target.mkdir(parents=True)
    local.mkdir()
    return ErasureJournal(
        JOURNAL_MODULE,
        key=ErasureKey(bytes(range(32))),
        target_dir=target,
        local_dir=local,
        audit=rows.append,
        writer="papaia-data",
    )


async def _up() -> bool:
    return True


# --- the start check in the service --------------------------------------------


def test_a_service_behind_its_journal_serves_nothing_until_the_core_replays(
    tmp_path: Path,
) -> None:
    rows: list[dict[str, Any]] = []
    journal = _journal(tmp_path, rows)
    services = wire(HealthMonitor(database=_up, identity=_up), FakeIssuer(FakeClock()))
    # A deletion the restored database does not know yet.
    services.me.add_project(PERSON, "0b9c6f1e-1", "Frage")  # type: ignore[attr-defined]
    journal.record(Kind.ERASE, object_ref="project:0b9c6f1e-1", sub=PERSON, reason="user_request")
    state = ErasureState(journal, services.me, audit=rows.append)  # type: ignore[arg-type]
    app = create_app(dataclasses.replace(services, erasure=state))

    with TestClient(app) as client:
        refused = client.get("/api/v1/me", headers={"X-Papaia-Correlation-Id": CORRELATION})
        assert refused.status_code == 503
        assert refused.headers["Retry-After"] == "60"
        assert refused.json()["code"] == "PK-UPSTREAM-001"
        assert client.get("/healthz").json() == {"status": "down"}
        assert client.get("/healthz").status_code == 503
        assert client.get("/readyz").status_code == 503
        assert [row["event"] for row in rows if row["event"].startswith("state_epoch")] == [
            "state_epoch_behind"
        ]

        response = asyncio.run(
            state.handle_lifecycle(
                b'{"action": "erasure-replay"}',
                caller="papaia-lifecycle",
                correlation_id=CORRELATION,
            )
        )
        assert response.body["ready"] is True
        assert client.get("/healthz").json() == {"status": "ok"}
        assert client.get("/readyz").status_code == 200
        # The request now reaches the rights check (no token: 401).
        assert client.get("/api/v1/me").status_code == 401
    assert services.me.projects_by_id == {}  # type: ignore[attr-defined]


def test_the_lifecycle_action_is_not_served_on_the_public_port(tmp_path: Path) -> None:
    rows: list[dict[str, Any]] = []
    services = wire(HealthMonitor(database=_up, identity=_up), FakeIssuer(FakeClock()))
    state = ErasureState(_journal(tmp_path, rows), services.me, audit=rows.append)  # type: ignore[arg-type]
    with TestClient(create_app(dataclasses.replace(services, erasure=state))) as client:
        answer = client.post(
            "/internal/lifecycle",
            json={"action": "erasure-replay"},
            headers={"X-Papaia-Client-Identity": "papaia-lifecycle"},
        )
        assert answer.status_code == 404


# --- the caller from the certificate -------------------------------------------


@pytest.mark.parametrize(
    ("peercert", "caller"),
    [
        ({"subject": ((("commonName", "papaia-lifecycle"),),)}, "papaia-lifecycle"),
        (
            {"subject": ((("organizationName", "papaia"),), (("commonName", "papaia-lifecycle"),))},
            "papaia-lifecycle",
        ),
        ({"subject": ((("commonName", "a"),), (("commonName", "b"),))}, None),
        ({"subject": ((("commonName", "Papaia Lifecycle"),),)}, None),
        ({"subject": ()}, None),
        ({}, None),
        (None, None),
    ],
)
def test_the_caller_is_the_single_common_name_of_the_certificate(
    peercert: dict[str, Any] | None, caller: str | None
) -> None:
    assert caller_of(peercert) == caller


# --- the listener with real certificates -----------------------------------------


@dataclasses.dataclass(frozen=True)
class Pki:
    tls: TlsFiles
    clients: dict[str, tuple[Path, Path]]
    ca: Path


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _write(
    path: Path, key: ec.EllipticCurvePrivateKey, cert: x509.Certificate
) -> tuple[Path, Path]:
    key_file = path.with_suffix(".key")
    key_file.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return path, key_file


def _ca(cn: str) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(cn))
        .issuer_name(_name(cn))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256())
    )
    return key, cert


def _leaf(
    ca: tuple[ec.EllipticCurvePrivateKey, x509.Certificate], cn: str, *, server: bool
) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
    import ipaddress

    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.UTC)
    usage = ExtendedKeyUsageOID.SERVER_AUTH if server else ExtendedKeyUsageOID.CLIENT_AUTH
    builder = (
        x509.CertificateBuilder()
        .subject_name(_name(cn))
        .issuer_name(ca[1].subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
    )
    if server:
        builder = builder.add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
    return key, builder.sign(ca[0], hashes.SHA256())


@pytest.fixture
def pki(tmp_path: Path) -> Pki:
    folder = tmp_path / "pki"
    folder.mkdir()
    platform = _ca("papaia platform")
    stranger = _ca("somewhere else")
    ca_file = folder / "ca.crt"
    ca_file.write_bytes(platform[1].public_bytes(serialization.Encoding.PEM))
    cert, key = _write(folder / "server.crt", *_leaf(platform, "papaia-data", server=True))
    clients = {
        name: _write(folder / f"{name}.crt", *_leaf(issuer, name, server=False))
        for name, issuer in (
            ("papaia-lifecycle", platform),
            ("papaia-studio", platform),
        )
    }
    clients["forged"] = _write(
        folder / "forged.crt", *_leaf(stranger, "papaia-lifecycle", server=False)
    )
    return Pki(TlsFiles(str(cert), str(key), str(ca_file)), clients, ca_file)


async def _post(
    port: int,
    pki: Pki,
    client: str | None,
    body: bytes,
    *,
    extra: str = "",
    path: str = "/internal/lifecycle",
) -> tuple[int, bytes]:
    context = ssl.create_default_context(cafile=str(pki.ca))
    context.check_hostname = False
    if client is not None:
        cert, key = pki.clients[client]
        context.load_cert_chain(str(cert), str(key))
    reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=context)
    request = (
        f"POST {path} HTTP/1.1\r\nHost: papaia-data\r\nContent-Type: application/json\r\n"
        f"X-Papaia-Correlation-Id: {CORRELATION}\r\n{extra}"
        f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    ).encode() + body
    writer.write(request)
    await writer.drain()
    raw = await reader.read()
    writer.close()
    head, _, payload = raw.partition(b"\r\n\r\n")
    return int(head.split(b" ", 2)[1]), payload


def test_the_listener_serves_the_lifecycle_service_with_its_certificate_only(
    tmp_path: Path, pki: Pki
) -> None:
    from definitions_double import MemoryStore
    from me_double import MemoryMeStore

    rows: list[dict[str, Any]] = []
    state = ErasureState(_journal(tmp_path, rows), MemoryMeStore(MemoryStore()), audit=rows.append)
    body = b'{"action": "erasure-replay"}'

    async def main() -> None:
        await state.check()
        listener = Listener(state, pki.tls, host="127.0.0.1", port=0)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        task = asyncio.create_task(listener.serve(sock))
        try:
            status, payload = await _post(port, pki, "papaia-lifecycle", body)
            assert status == 200, payload
            assert b'"ready":true' in payload.replace(b" ", b"")
            # Another module of the platform: a valid certificate, not on the list.
            assert (await _post(port, pki, "papaia-studio", body))[0] == 403
            # A header naming the core changes nothing.
            spoofed = await _post(
                port,
                pki,
                "papaia-studio",
                body,
                extra="X-Papaia-Client-Identity: papaia-lifecycle\r\n",
            )
            assert spoofed[0] == 403
            assert (await _post(port, pki, "papaia-lifecycle", body, path="/api/v1/me"))[0] == 404
            # Without a certificate of the platform CA there is no connection at all.
            for client in (None, "forged"):
                with pytest.raises((ssl.SSLError, ConnectionError, ValueError, IndexError)):
                    await _post(port, pki, client, body)
        finally:
            listener.stop()
            await task

    asyncio.run(main())
    events = [(row["event"], row["result"]) for row in rows]
    assert ("erasure_replayed", "allowed") in events
    assert events.count(("lifecycle_request_rejected", "denied")) == 2
