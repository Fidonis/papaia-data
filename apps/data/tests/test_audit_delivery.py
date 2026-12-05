"""Delivery of the audit outbox with the core's audit certificate (Data #5; DAT-25, GV-01).

`data` delivers the outbox of `data-db` to `papaia-audit` with the audit
client certificate the core issues for the source `papaia-data` from the
ingest CA of papaia-audit, from the folder `DATA_AUDIT_CLIENT_DIR` that
data-audit-init fills at every start of the add-on. The files are read at
each delivery: while they are missing or unusable the rows wait in the
outbox and the service runs on; once they are there the next attempt
delivers. The handshake tests run against a local TLS server that stands in
for the ingest and keeps its rule that a row's writer names the source of
the client certificate.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import http.server
import ipaddress
import json
import logging
import re
import shutil
import ssl
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import pytest
from audit_double import FakePool
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from papaia_kit.audit.transport import IngestError

from papaia_data import audit, authz
from papaia_data.audit import (
    AUDIT_CLIENT_FILES,
    AUDIT_SOURCE,
    CLIENT_MISSING,
    CLIENT_UNUSABLE,
    AuditClientTransport,
    Outbox,
    transport_from_settings,
)
from papaia_data.config import DEFAULT_AUDIT_URL, Settings

KIT_LOG = "papaia_kit.audit.writer"
NOW = dt.datetime.now(dt.UTC)
CORRELATION = "0b9e8d7c-6a5b-4c3d-9e2f-1a0b9c8d7e6f"
VALID = {
    "DATA_DB_HOST": "data-db",
    "DATA_DB_NAME": "data",
    "DATA_DB_USER": "data",
    "DATA_DB_PASSWORD": "s3cr3t-value-for-tests-only",
    "DATA_DB_SERVICE_PASSWORD": "s3rv1ce-value-for-tests-only",
    "DATA_IDENTITY_URL": "https://auth.example.invalid/realms/papaia",
    "DATA_PUBLIC_URL": "https://data.example.invalid",
}


def _row() -> dict[str, Any]:
    return {
        "format": "papaia.audit/1",
        "time": "2026-11-23T09:14:03.120Z",
        "correlation_id": CORRELATION,
        "writer": authz.WRITER,
        "result": "allowed",
        "event": "operation",
        "role": "server",
        "sub": "3f1a2b4c-5d6e-4f70-8a9b-0c1d2e3f4a5b",
        "identity_kind": "person",
        "service_account": None,
        "azp": "papaia-data-ui",
        "catalog_id": "data.console",
        "operation": "create_dataset",
        "effect": "write",
    }


def _name(cn: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


class Ca:
    """A throwaway stand-in for the core's ingest CA of papaia-audit."""

    def __init__(self, cn: str = "papaia-audit ingest CA") -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.cert = (
            x509.CertificateBuilder()
            .subject_name(_name(cn))
            .issuer_name(_name(cn))
            .public_key(self.key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(NOW - dt.timedelta(minutes=1))
            .not_valid_after(NOW + dt.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(self.key.public_key()), critical=False
            )
            .sign(self.key, hashes.SHA256())
        )
        self.pem = self.cert.public_bytes(serialization.Encoding.PEM)

    def leaf(self, cn: str, *, server: bool) -> tuple[bytes, bytes, int]:
        """Certificate and key (PEM) and the serial number; a server is named by its IP."""
        key = ec.generate_private_key(ec.SECP256R1())
        usage = ExtendedKeyUsageOID.SERVER_AUTH if server else ExtendedKeyUsageOID.CLIENT_AUTH
        builder = (
            x509.CertificateBuilder()
            .subject_name(_name(cn))
            .issuer_name(self.cert.subject)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(NOW - dt.timedelta(minutes=1))
            .not_valid_after(NOW + dt.timedelta(days=1))
            .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(self.key.public_key()),
                critical=False,
            )
        )
        if server:
            address = x509.IPAddress(ipaddress.ip_address(cn))
            builder = builder.add_extension(x509.SubjectAlternativeName([address]), critical=False)
        cert = builder.sign(self.key, hashes.SHA256())
        pem = key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        return cert.public_bytes(serialization.Encoding.PEM), pem, cert.serial_number


def _client_folder(folder: Path, ca: Ca, ca_file: Ca | None = None) -> int:
    """The three files as the core issues them for papaia-data (the key 0600),
    put in place as a whole the way data-audit-init does: a new folder renamed
    over the old one. Returns the serial number of the certificate."""
    cert, key, serial = ca.leaf(AUDIT_SOURCE, server=False)
    staged = folder.with_name(folder.name + ".new")
    staged.mkdir()
    (staged / "ca.crt").write_bytes((ca_file or ca).pem)
    (staged / "client.crt").write_bytes(cert)
    (staged / "client.key").write_bytes(key)
    (staged / "client.key").chmod(0o600)
    if folder.exists():
        shutil.rmtree(folder)
    staged.rename(folder)
    return serial


class Ingest:
    """A stand-in for the ingest of papaia-audit on 127.0.0.1: a server
    certificate of the ingest CA, a client certificate of that CA required.
    Like papaia-audit it stores a row only while the part of its writer
    before the first "/" is the source of the client certificate, and
    acknowledges the stored rows in order."""

    def __init__(self, ca: Ca, folder: Path) -> None:
        cert, key, _ = ca.leaf("127.0.0.1", server=True)
        folder.mkdir()
        (folder / "server.crt").write_bytes(cert)
        (folder / "server.key").write_bytes(key)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(folder / "server.crt", folder / "server.key")
        context.load_verify_locations(cadata=ca.pem.decode("ascii"))
        context.verify_mode = ssl.CERT_REQUIRED
        self.stored: list[dict[str, Any]] = []
        # (common name, serial number) of the client certificate of each call.
        self.clients: list[tuple[str, int]] = []
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        self.url = f"https://127.0.0.1:{self.server.server_address[1]}/v1/ingest"

    def _handler(self) -> type[http.server.BaseHTTPRequestHandler]:
        ingest = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - the name http.server calls
                peer: dict[str, Any] = dict(
                    cast(ssl.SSLSocket, self.connection).getpeercert() or {}
                )
                subject = {key: value for part in peer["subject"] for key, value in part}
                source = str(subject["commonName"])
                ingest.clients.append((source, int(peer["serialNumber"], 16)))
                body = self.rfile.read(int(self.headers["Content-Length"]))
                acknowledged = []
                for line in body.splitlines():
                    row = json.loads(line)
                    if str(row["writer"]).split("/", 1)[0] != source:
                        break
                    ingest.stored.append(row)
                    acknowledged.append(
                        {"source_seq": row["source_seq"], "seq": len(ingest.stored)}
                    )
                answer = json.dumps({"acknowledged": acknowledged}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *_args: Any) -> None:
                return None

        return Handler

    @contextmanager
    def running(self) -> Iterator[Ingest]:
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        try:
            yield self
        finally:
            self.server.shutdown()
            self.server.server_close()
            thread.join()


def _settings(folder: Path | None, **more: str) -> Settings:
    env = dict(VALID, **more)
    if folder is not None:
        env["DATA_AUDIT_CLIENT_DIR"] = str(folder)
    return Settings.from_env(env)


def _outbox(pool: FakePool, folder: Path, **more: str) -> Outbox:
    transport = transport_from_settings(_settings(folder, **more))
    assert transport is not None
    return Outbox(lambda: pool, transport)


def _record(outbox: Outbox, count: int) -> None:
    async def main() -> None:
        for _ in range(count):
            await outbox.record(_row())

    asyncio.run(main())


def _deliver(outbox: Outbox) -> Any:
    return asyncio.run(outbox.deliver_once())


def test_without_the_folder_setting_nothing_is_delivered() -> None:
    assert transport_from_settings(_settings(None)) is None
    assert DEFAULT_AUDIT_URL == "https://papaia-audit:8443/v1/ingest"


def test_the_ingest_address_is_https_only(tmp_path: Path) -> None:
    """Checked when the transport is made, while no certificate is there yet."""
    with pytest.raises(ValueError, match="https"):
        AuditClientTransport(tmp_path, "http://papaia-audit:8443/v1/ingest")
    assert AuditClientTransport(tmp_path, DEFAULT_AUDIT_URL).url == DEFAULT_AUDIT_URL


def test_without_the_certificate_data_starts_and_the_rows_wait(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    pool = FakePool()
    # The start reads the folder and names the missing files at once.
    outbox = _outbox(pool, tmp_path / "audit")
    assert outbox.delivers
    assert "ca.crt, client.crt, client.key" in caplog.text
    _record(outbox, 2)
    for _ in range(2):
        result = _deliver(outbox)
        assert (result.error, result.acknowledged) == ("tls", 0)
    assert sorted(pool.rows) == [1, 2]
    # The kit's line names the missing certificate at every attempt, Data's own once.
    kit = [r.getMessage() for r in caplog.records if r.name == KIT_LOG]
    assert kit == ["audit delivery failed: tls (2 rows, kept, audit_client_missing)"] * 2
    assert caplog.text.count("audit client certificate of papaia-data missing") == 1
    transport = AuditClientTransport(tmp_path / "audit", DEFAULT_AUDIT_URL)
    with pytest.raises(IngestError) as failed:
        asyncio.run(transport.send(b"{}\n"))
    assert (failed.value.reason, failed.value.detail) == ("tls", CLIENT_MISSING)


def test_unusable_files_hold_the_rows_and_never_show_their_content(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    folder = tmp_path / "audit"
    folder.mkdir()
    for name in AUDIT_CLIENT_FILES:
        (folder / name).write_text("not a certificate", encoding="ascii")
    assert AuditClientTransport(folder, DEFAULT_AUDIT_URL).check() == CLIENT_UNUSABLE
    pool = FakePool()
    outbox = _outbox(pool, folder)
    _record(outbox, 1)
    assert _deliver(outbox).error == "tls"
    assert sorted(pool.rows) == [1]
    assert CLIENT_UNUSABLE in caplog.text
    assert "not a certificate" not in caplog.text


def test_a_certificate_that_arrives_after_the_start_delivers_the_waiting_rows(
    tmp_path: Path,
) -> None:
    """The core issues the certificate later and data-audit-init copies it at
    the next start of the add-on, while `data` keeps running: the next
    attempt reads the files."""
    ca = Ca()
    ingest = Ingest(ca, tmp_path / "server")
    folder = tmp_path / "audit"
    pool = FakePool()
    outbox = _outbox(pool, folder, DATA_AUDIT_URL=ingest.url)
    _record(outbox, 2)
    with ingest.running():
        assert _deliver(outbox).error == "tls"
        serial = _client_folder(folder, ca)
        assert AuditClientTransport(folder, ingest.url).check() is None
        result = _deliver(outbox)
    assert (result.error, result.sent, result.acknowledged) == (None, 2, 2)
    assert pool.rows == {}
    # The source is the certificate's, and every row names it as its writer.
    assert ingest.clients == [(AUDIT_SOURCE, serial)]
    assert [row["writer"] for row in ingest.stored] == ["papaia-data", "papaia-data"]
    assert [row["source_seq"] for row in ingest.stored] == [1, 2]


def test_a_replaced_certificate_is_presented_without_a_restart(tmp_path: Path) -> None:
    """`audit cert` replaces the certificate; the old one stops working at
    papaia-audit, so the next delivery presents the new files."""
    ca = Ca()
    ingest = Ingest(ca, tmp_path / "server")
    folder = tmp_path / "audit"
    first = _client_folder(folder, ca)
    pool = FakePool()
    outbox = _outbox(pool, folder, DATA_AUDIT_URL=ingest.url)
    _record(outbox, 1)
    with ingest.running():
        assert _deliver(outbox).acknowledged == 1
        second = _client_folder(folder, ca)
        _record(outbox, 1)
        assert _deliver(outbox).acknowledged == 1
    assert first != second
    assert ingest.clients == [(AUDIT_SOURCE, first), (AUDIT_SOURCE, second)]


def test_the_server_is_checked_against_the_ingest_ca_of_the_folder(tmp_path: Path) -> None:
    """A server whose certificate does not chain to `ca.crt` of the folder
    gets no row; the rows wait."""
    ca = Ca()
    ingest = Ingest(ca, tmp_path / "server")
    folder = tmp_path / "audit"
    _client_folder(folder, ca, ca_file=Ca("another CA"))
    transport = AuditClientTransport(folder, ingest.url)
    pool = FakePool()
    outbox = _outbox(pool, folder, DATA_AUDIT_URL=ingest.url)
    _record(outbox, 1)
    with ingest.running():
        with pytest.raises(IngestError) as refused:
            transport.send_now(b"{}\n")
        result = _deliver(outbox)
    assert refused.value.reason == "tls"
    assert result.error == "tls"
    assert sorted(pool.rows) == [1]
    assert ingest.stored == []


def test_every_writer_of_the_module_names_the_audit_source() -> None:
    """papaia-audit stores a row only when the part of its writer before the
    first "/" is the source of the client certificate; one row of another
    writer would hold back every later one in the outbox."""
    assert authz.WRITER == AUDIT_SOURCE
    package = Path(audit.__file__).parent
    uses: list[str] = []
    for path in sorted(package.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        uses += re.findall(r'(?:"writer":|\bwriter=)\s*([^,\s)]+)', text)
    assert uses
    assert set(uses) == {"WRITER"}, uses
