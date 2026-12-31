"""Start the service `data`: `python -m papaia_data`.

Reads the settings from the environment, refuses to start on an invalid one
(exit 2, naming the variable), reads the allow list of the audience
`papaia-data` (a missing file releases no client; a malformed one stops the
start), loads or creates the keys of `papaia-data-ui` and of the chain holder
`papaia-data`, publishes their public key sets, reads the four-eyes setting
from the platform catalog (missing: on), loads the handover schema of its
contract version (another version stops the start), opens the definition store
on `data-db` (applying missing migrations; a schema the service does not know
stops the start), applies the stored limits and locks of the sources, opens the
erasure journal when it is configured (an unusable key stops the start), writes
every audit row into the outbox on `data-db` and delivers it to `papaia-audit`
with the audit client certificate of the folder `DATA_AUDIT_CLIENT_DIR`
(missing or unusable files never stop the start: the rows wait in the outbox,
and the log names the missing files), reads the key of the model gateway
(without an address or a usable key suggestions are off; nothing else
changes) and serves on port 8080 of every interface of the container. The
compose file publishes no host port;
the proxy reaches the service on the add-on's network. With the erasure
journal the kit's start check runs before anything is served, and with the
certificate of the lifecycle listener the core start gate reaches
`POST /internal/lifecycle` on port 8443 (mutual TLS).

`python -m papaia_data erasure-replay` is the module action of
`papaia-ctl restore`, `rollback` and `recover-snapshot` (contract generation
14): with the database up and before the service starts, it migrates the
restored database and applies every erasure journal line after its applied
seq again. The core passes `PAPAIA_ERASURE_TRIGGER` (`restore`, `rollback`,
`recover-snapshot`) and `PAPAIA_CORRELATION_ID`, and `PAPAIA_ERASURE_TARGET=none`
when it keeps no journal at a backup target: then the local copy of the journal
is applied. Exit 0: done; 1: failed, the core keeps Data down and runs it again
at the next start; 2: wrong call.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import uvicorn
from papaia_kit.catalog import ServicesReader
from papaia_kit.exchange import PrivateKeyJwt

from papaia_data.app import Services, create_app
from papaia_data.approvals import FourEyes
from papaia_data.audit import Outbox, transport_from_settings
from papaia_data.authz import Access, AzpAllowList, load_allowlist
from papaia_data.config import ConfigError, Settings
from papaia_data.definitions.store import PostgresStore
from papaia_data.erasure import NO_TARGET, ErasureState
from papaia_data.handover.contract import Contract, ContractError
from papaia_data.handover.studio import Studio
from papaia_data.health import HealthMonitor, database_probe, identity_probe
from papaia_data.identity import CHAIN_HOLDER, UI_CLIENT
from papaia_data.identity.exchange import ChainExchange, SelfExchange
from papaia_data.identity.keys import KeyFileError, load_or_create, publish_jwks
from papaia_data.identity.oidc import BackChannel, Identity
from papaia_data.identity.signin import SessionStore, SignIn
from papaia_data.lifecycle import Listener, TlsFiles
from papaia_data.me import journal as erasure
from papaia_data.me.store import PostgresMeStore
from papaia_data.projects.store import PostgresProjectStore
from papaia_data.sources import McpTransport, PersonTokens, SourceCatalog, SourceGateway
from papaia_data.sources.evidence_store import PostgresEvidence
from papaia_data.sources.limit_store import PostgresLimitStore
from papaia_data.sources.protection import Protection
from papaia_data.suggest import gateway as model_gateway
from papaia_data.tasks.store import PostgresTaskStore
from papaia_data.ui.shell import UiContext

PORT = 8080
USAGE = "usage: python -m papaia_data [erasure-replay]"


class ChainKeyError(KeyFileError):
    """The key of the chain holder is unusable; the message names no key material."""

    subject = f"key of {CHAIN_HOLDER}"


class LifecycleTlsError(ValueError):
    """Certificate, key or CA of the lifecycle listener is unusable; names no file content."""

    subject = "lifecycle listener"


class AuditDeliveryError(ValueError):
    """The address of the audit delivery is refused; a missing certificate is not an error."""

    subject = "audit delivery"


def build_services(
    settings: Settings, allowlist: AzpAllowList, journal: erasure.Journal | None = None
) -> Services:
    """Everything the routes need.

    ContractError when the handover schema is missing or of another contract
    version; KeyFileError when the client key is unusable; AuditDeliveryError
    when the address of the audit delivery is refused (never for the audit
    client certificate, whose rows wait while it is missing); ValueError when
    the check chain cannot run with the settings (for example an http issuer).
    """
    contract = Contract.from_file(Path(settings.handover_schema_file))
    signer = load_or_create(Path(settings.ui_key_file))
    publish_jwks(signer, Path(settings.ui_jwks_file))
    auth = PrivateKeyJwt(signer)
    try:
        chain_signer = load_or_create(Path(settings.chain_key_file))
        publish_jwks(chain_signer, Path(settings.chain_jwks_file))
    except KeyFileError as exc:
        raise ChainKeyError(str(exc)) from None
    try:
        transport = transport_from_settings(settings)
    except ValueError as exc:
        raise AuditDeliveryError(str(exc)) from None
    channel = BackChannel(settings.identity_url, settings.identity_internal_url)
    identity = Identity(
        issuer=settings.identity_url, discovery_url=settings.discovery_url, channel=channel
    )
    exchange = SelfExchange(identity=identity, auth=auth)
    sign_in = SignIn(
        identity=identity,
        auth=auth,
        redirect_uri=settings.redirect_uri,
        post_logout_uri=f"{settings.public_url}/",
        sessions=SessionStore(),
    )
    store = PostgresStore(settings)
    # Every audit row goes into the outbox of data-db (DAT-25, ADR 0024).
    outbox = Outbox(lambda: store.pool, transport)
    access = Access.build(
        identity=identity, allowlist=allowlist, sessions=sign_in.sessions, trail=outbox
    )
    monitor = HealthMonitor(database=database_probe(settings), identity=identity_probe(settings))
    chain = ChainExchange(identity=identity, auth=PrivateKeyJwt(chain_signer))
    sources = SourceGateway(
        catalog=SourceCatalog(Path(settings.catalog_file)),
        tokens=PersonTokens(exchange, chain),
        transport=McpTransport(),
        protection=Protection(
            person_concurrent=settings.person_concurrent,
            person_per_minute=settings.person_per_minute,
        ),
        audit=outbox.sink,
    )
    # One reader of the platform catalog for the frame, the four-eyes rule and Studio.
    platform = ServicesReader(settings.catalog_file)
    ui = UiContext(public_url=settings.public_url, issuer=settings.identity_url, catalog=platform)
    me = PostgresMeStore(store)
    erasure_state = None
    lifecycle = None
    if isinstance(journal, erasure.KitJournal):
        erasure_state = ErasureState(
            journal.kit, me, audit=outbox.sink, callers=settings.lifecycle_callers
        )
        if settings.lifecycle_files is not None:
            try:
                lifecycle = Listener(erasure_state, TlsFiles(*settings.lifecycle_files))
            except OSError as exc:  # ssl.SSLError included
                raise LifecycleTlsError(type(exc).__name__) from None
    return Services(
        monitor=monitor,
        sign_in=sign_in,
        exchange=exchange,
        access=access,
        store=store,
        four_eyes=FourEyes(platform.get),
        limits=PostgresLimitStore(store),
        sources=sources,
        evidence=PostgresEvidence(store),
        ui=ui,
        contract=contract,
        # A missing catalog is a stack without Studio: the handover is not offered.
        studio=Studio(platform.get),
        public_url=settings.public_url,
        me=me,
        tasks=PostgresTaskStore(store),
        projects=PostgresProjectStore(store),
        export_class_max=settings.export_class_max,
        journal=journal,
        model=model_gateway.load(settings.model_url, Path(settings.model_key_file)),
        outbox=outbox,
        erasure=erasure_state,
        lifecycle=lifecycle,
    )


def _open_journal(settings: Settings) -> erasure.Journal | None:
    """The erasure journal when configured; exit 2 when its key or places are unusable."""
    try:
        return erasure.from_settings(settings)
    except (ValueError, OSError) as exc:
        print(f"papaia-data: erasure journal not usable: {exc}", file=sys.stderr)
        raise SystemExit(2) from None


async def _replay(
    settings: Settings,
    journal: erasure.KitJournal,
    trigger: str,
    correlation_id: str | None,
    local_dir: Path | None,
) -> int:
    """Open `data-db` (migrations included), apply the journal, close; the exit code."""
    store = PostgresStore(settings)
    try:
        await store.open()
    except Exception as exc:  # noqa: BLE001 - the cause may carry connection details
        print(
            f"papaia-data: erasure-replay: database not usable ({type(exc).__name__})",
            file=sys.stderr,
        )
        return 1
    outbox = Outbox(lambda: store.pool)
    outbox.bind()
    try:
        state = ErasureState(journal.kit, PostgresMeStore(store), audit=outbox.sink)
        return await state.replay(trigger, correlation_id, local_dir=local_dir)
    finally:
        outbox.unbind()
        await store.close()


def _erasure_replay() -> int:
    try:
        settings = Settings.from_env(os.environ)
    except ConfigError as exc:
        print(f"papaia-data: invalid configuration: {exc}", file=sys.stderr)
        return 2
    journal = _open_journal(settings)
    if not isinstance(journal, erasure.KitJournal):
        print("papaia-data: erasure-replay needs the erasure journal variables", file=sys.stderr)
        return 2
    trigger = os.environ.get("PAPAIA_ERASURE_TRIGGER", "")
    correlation_id = os.environ.get("PAPAIA_CORRELATION_ID") or None
    target = os.environ.get("PAPAIA_ERASURE_TARGET", "")
    if target not in ("", NO_TARGET):
        print("papaia-data: erasure-replay: unknown PAPAIA_ERASURE_TARGET", file=sys.stderr)
        return 2
    local_dir = None
    if target == NO_TARGET:
        assert settings.erasure_local_dir is not None  # noqa: S101 - set with the journal
        local_dir = Path(settings.erasure_local_dir)
    return asyncio.run(_replay(settings, journal, trigger, correlation_id, local_dir))


def main(argv: Sequence[str] = ()) -> int:
    """`python -m papaia_data` serves; `... erasure-replay` runs the module action."""
    if list(argv) == ["erasure-replay"]:
        return _erasure_replay()
    if argv:
        print(USAGE, file=sys.stderr)
        return 2
    return _serve()


def _serve() -> int:
    try:
        settings = Settings.from_env(os.environ)
    except ConfigError as exc:
        print(f"papaia-data: invalid configuration: {exc}", file=sys.stderr)
        return 2
    try:
        allowlist = load_allowlist(Path(settings.azp_allowlist_file))
    except (ValueError, OSError) as exc:
        print(f"papaia-data: allow list not usable: {exc}", file=sys.stderr)
        return 2
    journal = _open_journal(settings)
    try:
        services = build_services(settings, allowlist, journal)
    except (AuditDeliveryError, ChainKeyError, ContractError, LifecycleTlsError) as exc:
        what = "handover schema" if isinstance(exc, ContractError) else exc.subject
        print(f"papaia-data: {what} not usable: {exc}", file=sys.stderr)
        return 2
    except (KeyFileError, OSError) as exc:
        print(f"papaia-data: key of {UI_CLIENT} not usable: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"papaia-data: rights check not usable: {exc}", file=sys.stderr)
        return 2
    uvicorn.run(
        create_app(services),
        host="0.0.0.0",  # noqa: S104 - inside the container; no host port is published
        port=PORT,
        access_log=False,
        server_header=False,
        proxy_headers=False,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
