"""In-process identity service double for the tests of the service `data`.

`FakeIssuer` stands in for the realm `papaia` of the stack. It models what the
specification fixes for Data's two clients (security 1.2, 1.5; RE-59, RE-96)
and what the core's realm sync configures (CORE-044):

- `papaia-data-ui` signs in with the code flow, PKCE S256 and `private_key_jwt`;
  `data-self` admits as subject token only its own token without an `aud-*`
  scope (one hop), for the tool servers and, by `data-handover`, Studio.
- `papaia-data` (the chain holder) signs nobody in; `data-chain` admits as
  subject token only a token of an upstream origin (`papaia-studio-gateway`)
  whose `aud` is exactly `papaia-data`.

It is a model of the documented rules, not a replica of the identity service:
the realm itself is checked in the core's live realm tests and the joint tests.
Keys are made per test run; no credential is stored anywhere.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from definitions_double import MemoryStore
from evidence_double import MemoryEvidence
from jwt.algorithms import ECAlgorithm
from limits_double import MemoryLimitStore
from me_double import MemoryMeStore
from papaia_kit.audit import validate_event
from papaia_kit.authz import MISMATCH_EVENT, AzpAllowList
from papaia_kit.catalog import ServicesReader
from papaia_kit.exchange import PrivateKeyJwt
from projects_double import MemoryProjectStore
from studio_double import FakeGateway, catalog, studio_entry
from tasks_double import MemoryTaskStore

from papaia_data.app import Services
from papaia_data.approvals import FourEyes
from papaia_data.audit import CallbackTrail, Outbox, Trail
from papaia_data.authz import Access
from papaia_data.definitions.store import Store
from papaia_data.handover.contract import Contract
from papaia_data.handover.studio import Studio
from papaia_data.health import HealthMonitor
from papaia_data.identity.exchange import ChainExchange, SelfExchange
from papaia_data.identity.keys import Es256Signer
from papaia_data.identity.oidc import Identity, IdentityUnavailable
from papaia_data.identity.signin import SessionStore, SignIn
from papaia_data.me.journal import Journal
from papaia_data.sources import EvidenceStore, PersonTokens, SourceCatalog, SourceGateway
from papaia_data.sources.limit_store import LimitStore
from papaia_data.sources.mcp import McpTransport
from papaia_data.sources.protection import Protection
from papaia_data.ui.shell import UiContext

ISSUER = "https://auth.example.invalid/realms/papaia"
INTERNAL = "https://keycloak:8443/realms/papaia"
PUBLIC = "https://data.example.invalid"
DISCOVERY = f"{INTERNAL}/.well-known/openid-configuration"
TOKEN = f"{ISSUER}/protocol/openid-connect/token"
JWKS = f"{ISSUER}/protocol/openid-connect/certs"
AUTHORIZE = f"{ISSUER}/protocol/openid-connect/auth"
END_SESSION = f"{ISSUER}/protocol/openid-connect/logout"
EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"
ACCESS = "urn:ietf:params:oauth:token-type:access_token"
ASSERTION = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
UI = "papaia-data-ui"
HOLDER = "papaia-data"
STUDIO = "papaia-studio-gateway"
# The personal area's client: it calls the module API with exchanged person tokens.
ME = "papaia-me"
# Flow's console: reads only the task routes of Data (security 1.4, RE-71).
FLOW_CONSOLE = "flow-console"
# Dummy credential of the double only (HTTP Basic of the chain holder).
HOLDER_SECRET = "chain-holder-test-only"
UPSTREAM_ORIGINS = re.compile(r"^papaia-studio-gateway$")
UI_AUDIENCES = frozenset({"mcp-paperless", "mcp-qdrant", "mcp-mssql", "papaia-studio"})
HOLDER_AUDIENCES = frozenset({"mcp-paperless", "mcp-qdrant", "mcp-mssql"})
LIFETIME = 300
SCHEMA_FILE = Path(__file__).resolve().parents[3] / "schemas" / "data-handover-1.json"
# The sources the datasets of the definition templates read, with their
# declared class (DAT-24): what `wire` reads when a test names no catalog.
DATASET_SOURCES = Path(__file__).resolve().parent / "fixtures" / "dataset-sources.json"
PERSON = "0b9c6f1e-3f4a-4c55-9a51-2d0f3e6a7b10"
# Released for Data's audience in the tests: Studio's gateway (the first
# delivery's only caller of the API) and one service account, so that the
# identity-kind step is reached for it.
SERVICE_ACCOUNT = "svc-flow-events"
TEST_ALLOWLIST = AzpAllowList.from_dict(
    {
        "version": 1,
        "audiences": {
            HOLDER: {
                STUDIO: ["read", "write", "delete"],
                ME: ["read", "write", "delete"],
                FLOW_CONSOLE: ["read"],
                SERVICE_ACCOUNT: ["read", "write"],
            }
        },
    }
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


def _denied() -> tuple[int, bytes]:
    return 400, json.dumps({"error": "access_denied"}).encode()


@dataclass
class _Code:
    client_id: str
    redirect_uri: str
    challenge: str
    nonce: str
    sub: str
    sid: str


@dataclass
class FakeIssuer:
    """Identity service double; also the back channel (`get_json`, `post_form`)."""

    clock: FakeClock
    key: ec.EllipticCurvePrivateKey = field(
        default_factory=lambda: ec.generate_private_key(ec.SECP256R1())
    )
    kid: str = "issuer-key-1"
    client_keys: dict[str, dict[str, str]] = field(default_factory=dict)
    codes: dict[str, _Code] = field(default_factory=dict)
    requests: list[tuple[str, dict[str, str]]] = field(default_factory=list)
    reachable: bool = True
    # Deviations a test switches on to see that Data refuses them.
    access_azp: str = UI
    access_scope: str = "openid papaia-person"
    access_lifetime: int = LIFETIME
    id_audience: str = UI
    wrong_nonce: bool = False
    # Realm roles in the flat `roles` claim of the session token (PLT-14-A3);
    # None leaves the claim out.
    person_roles: list[str] | None = field(default_factory=lambda: ["data-member"])
    # `realm_access` of the session token as Keycloak's scope `roles` writes it
    # (`{"roles": [...]}`); None leaves the claim out.
    person_realm_access: object = None
    # `name` claim of the ID token; None leaves it out.
    person_name: str | None = "Anna Beispiel"

    # documents ------------------------------------------------------------
    def discovery(self) -> dict[str, Any]:
        return {
            "issuer": ISSUER,
            "authorization_endpoint": AUTHORIZE,
            "token_endpoint": TOKEN,
            "jwks_uri": JWKS,
            "end_session_endpoint": END_SESSION,
            "code_challenge_methods_supported": ["plain", "S256"],
            "token_endpoint_auth_methods_supported": ["private_key_jwt", "client_secret_basic"],
        }

    def jwks(self) -> dict[str, Any]:
        jwk = json.loads(ECAlgorithm.to_jwk(self.key.public_key()))
        return {"keys": [{**jwk, "kid": self.kid, "use": "sig", "alg": "ES256"}]}

    def get_json(self, url: str) -> dict[str, Any]:
        if not self.reachable:
            raise IdentityUnavailable("identity service not reachable")
        # The service must ask the internal address for discovery and route
        # the key set there too; the double answers both names of the issuer.
        routed = url.replace(ISSUER, INTERNAL)
        if routed == DISCOVERY:
            return self.discovery()
        if routed == JWKS.replace(ISSUER, INTERNAL):
            return self.jwks()
        raise IdentityUnavailable("unknown document")

    # tokens ---------------------------------------------------------------
    def sign(self, claims: Mapping[str, Any]) -> str:
        return jwt.encode(dict(claims), self.key, algorithm="ES256", headers={"kid": self.kid})

    def person_token(
        self,
        *,
        azp: str = UI,
        aud: str | list[str] | None = None,
        scope: str = "openid papaia-person",
        sub: str = PERSON,
        sid: str | None = "sid-1",
        lifetime: int = LIFETIME,
        roles: object = None,
        realm_access: object = None,
        auth_age: int = 5,
    ) -> str:
        now = int(self.clock())
        claims: dict[str, Any] = {
            "iss": ISSUER,
            "sub": sub,
            "sid": sid,
            "auth_time": now - auth_age,
            "azp": azp,
            "typ": "Bearer",
            "scope": scope,
            "iat": now,
            "exp": now + lifetime,
        }
        if sid is None:
            # A service account token: no session, no sign-in time.
            del claims["sid"], claims["auth_time"]
        if aud is not None:
            claims["aud"] = aud
        if roles is not None:
            claims["roles"] = roles
        if realm_access is not None:
            claims["realm_access"] = realm_access
        return self.sign(claims)

    def claims(self, token: str) -> dict[str, Any]:
        return dict(
            jwt.decode(
                token,
                self.key.public_key(),
                algorithms=["ES256"],
                audience=None,
                options={"verify_aud": False, "verify_exp": False, "verify_iat": False},
            )
        )

    # browser side ---------------------------------------------------------
    def authorize(self, location: str, *, sub: str = PERSON) -> dict[str, str]:
        """The person signs in; the query the issuer sends back to the callback."""
        parts = urlsplit(location)
        assert f"{parts.scheme}://{parts.netloc}{parts.path}" == AUTHORIZE
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        assert query["response_type"] == "code"
        assert query["code_challenge_method"] == "S256"
        code = secrets.token_urlsafe(24)
        self.codes[code] = _Code(
            query["client_id"],
            query["redirect_uri"],
            query["code_challenge"],
            query["nonce"],
            sub,
            "sid-1",
        )
        return {"code": code, "state": query["state"], "session_state": "sid-1", "iss": ISSUER}

    # token endpoint -------------------------------------------------------
    def post_form(
        self, url: str, form: Mapping[str, str], headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        if not self.reachable:
            raise OSError("identity service not reachable")
        self.requests.append((url, dict(form)))
        if url != TOKEN:
            return 404, b"{}"
        client = self._authenticate(form, headers)
        if client is None:
            return 401, json.dumps({"error": "invalid_client"}).encode()
        if form.get("grant_type") == "authorization_code":
            return self._code_grant(client, form)
        if form.get("grant_type") == EXCHANGE:
            return self._exchange(client, form)
        return 400, json.dumps({"error": "unsupported_grant_type"}).encode()

    def _authenticate(self, form: Mapping[str, str], headers: Mapping[str, str]) -> str | None:
        if form.get("client_assertion_type") == ASSERTION:
            client = form.get("client_id", "")
            jwk = self.client_keys.get(client)
            if jwk is None:
                return None
            try:
                claims = jwt.decode(
                    form["client_assertion"],
                    ECAlgorithm.from_jwk(json.dumps(jwk)),
                    algorithms=["ES256"],
                    audience=TOKEN,
                    issuer=client,
                    # The double runs on the test clock, not the wall clock.
                    options={
                        "require": ["exp", "jti", "sub"],
                        "verify_exp": False,
                        "verify_iat": False,
                    },
                )
            except jwt.PyJWTError:
                return None
            if claims["exp"] <= self.clock() or claims["exp"] - claims["iat"] > 60:
                return None
            return client if claims["sub"] == client else None
        basic = headers.get("Authorization", "")
        if basic == "Basic " + base64.b64encode(f"{HOLDER}:{HOLDER_SECRET}".encode()).decode():
            return HOLDER
        return None

    def _code_grant(self, client: str, form: Mapping[str, str]) -> tuple[int, bytes]:
        # papaia-data signs nobody in: the realm gives it no standard flow.
        if client != UI:
            return 400, json.dumps({"error": "unauthorized_client"}).encode()
        code = self.codes.pop(form.get("code", ""), None)
        if (
            code is None
            or code.client_id != client
            or code.redirect_uri != form.get("redirect_uri")
        ):
            return 400, json.dumps({"error": "invalid_grant"}).encode()
        verifier = form.get("code_verifier", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(
            b"="
        )
        if challenge.decode() != code.challenge:
            return 400, json.dumps({"error": "invalid_grant"}).encode()
        now = int(self.clock())
        id_claims: dict[str, Any] = {
            "iss": ISSUER,
            "sub": code.sub,
            "aud": self.id_audience,
            "azp": UI,
            "sid": code.sid,
            "nonce": "other" if self.wrong_nonce else code.nonce,
            "auth_time": now,
            "iat": now,
            "exp": now + LIFETIME,
        }
        if self.person_name is not None:
            id_claims["name"] = self.person_name
        id_token = self.sign(id_claims)
        access = self.person_token(
            azp=self.access_azp,
            scope=self.access_scope,
            sub=code.sub,
            sid=code.sid,
            lifetime=self.access_lifetime,
            roles=self.person_roles,
            realm_access=self.person_realm_access,
        )
        body = {
            "access_token": access,
            "id_token": id_token,
            "refresh_token": "refresh-" + secrets.token_urlsafe(16),
            "token_type": "Bearer",
            "expires_in": LIFETIME,
            "refresh_expires_in": 1800,
            "scope": "openid papaia-person",
            "session_state": code.sid,
            "not-before-policy": 0,
        }
        return 200, json.dumps(body).encode()

    @staticmethod
    def _admitted(client: str, subject: Mapping[str, Any], audience: str) -> bool:
        aud = subject.get("aud")
        single = aud[0] if isinstance(aud, list) and len(aud) == 1 else aud
        if client == HOLDER:
            # data-chain: an upstream origin's token for Data's API only.
            return (
                bool(UPSTREAM_ORIGINS.match(str(subject.get("azp"))))
                and single == HOLDER
                and audience in HOLDER_AUDIENCES
            )
        # data-self / data-handover: the own session token, one hop.
        scope = str(subject.get("scope", ""))
        return (
            subject.get("azp") == UI
            and not re.search(r"(^| )aud-", scope)
            and audience in UI_AUDIENCES
        )

    def _exchange(self, client: str, form: Mapping[str, str]) -> tuple[int, bytes]:
        audience = form.get("audience", "")
        if form.get("scope") != f"aud-{audience}":
            return _denied()
        try:
            subject = jwt.decode(
                form.get("subject_token", ""),
                self.key.public_key(),
                algorithms=["ES256"],
                options={"verify_aud": False, "verify_exp": False, "verify_iat": False},
            )
        except jwt.PyJWTError:
            return 400, json.dumps({"error": "invalid_token"}).encode()
        if subject["exp"] <= self.clock():
            return 400, json.dumps({"error": "invalid_token"}).encode()
        if not self._admitted(client, subject, audience):
            return _denied()
        now = int(self.clock())
        exp = min(int(subject["exp"]), now + LIFETIME)
        token = self.sign(
            {
                "iss": ISSUER,
                "sub": subject["sub"],
                "sid": subject.get("sid"),
                "auth_time": subject.get("auth_time"),
                "azp": client,
                "aud": audience,
                "typ": "Bearer",
                "scope": f"openid papaia-person aud-{audience}",
                "iat": now,
                "exp": exp,
            }
        )
        body = {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": exp - now,
            "issued_token_type": ACCESS,
            "scope": f"openid papaia-person aud-{audience}",
        }
        return 200, json.dumps(body).encode()


def checked(take: Callable[[dict[str, Any]], None]) -> Callable[[dict[str, Any]], None]:
    """`take` behind the audit schema: a row the outbox would refuse fails the request here too.

    Two rows of the kit's check chain are not checked: a refusal without a full
    identity (#16) and `origin_header_mismatch`, an event the schema of the kit
    does not list.
    """

    def sink(row: dict[str, Any]) -> None:
        known = None not in (row["sub"], row["identity_kind"], row["azp"])
        if known and row["event"] != MISMATCH_EVENT:
            # The writer of the outbox gives a row its number.
            validate_event({**row, "source_seq": 1})
        take(row)

    return sink


def wire(
    monitor: HealthMonitor,
    issuer: FakeIssuer,
    *,
    allowlist: AzpAllowList = TEST_ALLOWLIST,
    audit: Callable[[dict[str, Any]], None] | None = None,
    trail: Trail | None = None,
    store: Store | None = None,
    catalog_file: Path | None = None,
    four_eyes: FourEyes | None = None,
    studio: Studio | None = None,
    journal: Journal | None = None,
    limits: LimitStore | None = None,
    protection: Protection | None = None,
    evidence: EvidenceStore | None = None,
) -> Services:
    """The service's objects against the double, as `__main__` builds them.

    `audit` takes every row as it is handed over, once it passed the audit
    schema (`checked`), as the outbox checks it; `trail` replaces the whole
    audit path, for example with an `Outbox` on a pool double.
    """
    if trail is None and audit is not None:
        trail = CallbackTrail(checked(audit))
    signer = Es256Signer(ec.generate_private_key(ec.SECP256R1()))
    (jwk,) = signer.public_jwks()["keys"]
    issuer.client_keys[UI] = jwk
    # The chain holder has a key of its own (client_keys of the manifest).
    chain_signer = Es256Signer(ec.generate_private_key(ec.SECP256R1()))
    (chain_jwk,) = chain_signer.public_jwks()["keys"]
    issuer.client_keys[HOLDER] = chain_jwk
    identity = Identity(issuer=ISSUER, discovery_url=DISCOVERY, channel=issuer, clock=issuer.clock)
    auth = PrivateKeyJwt(signer)
    sign_in = SignIn(
        identity=identity,
        auth=auth,
        redirect_uri=f"{PUBLIC}/auth/callback",
        post_logout_uri=f"{PUBLIC}/",
        sessions=SessionStore(clock=issuer.clock),
        clock=issuer.clock,
    )
    exchange = SelfExchange(identity=identity, auth=auth, clock=issuer.clock)
    access = Access.build(
        identity=identity,
        allowlist=allowlist,
        sessions=sign_in.sessions,
        trail=trail,
        clock=issuer.clock,
    )
    chain = ChainExchange(identity=identity, auth=PrivateKeyJwt(chain_signer), clock=issuer.clock)
    sources = SourceGateway(
        catalog=SourceCatalog(catalog_file or DATASET_SOURCES),
        tokens=PersonTokens(exchange, chain),
        transport=McpTransport(),
        audit=None if trail is None else trail.sink,
        protection=protection or Protection(clock=issuer.clock),
        clock=issuer.clock,
    )
    platform = ServicesReader(catalog_file, clock=issuer.clock) if catalog_file else None
    ui = UiContext(public_url=PUBLIC, issuer=ISSUER, catalog=platform)
    if four_eyes is None:
        # As in `__main__`: the frame's reader; no catalog fails closed (four eyes on).
        four_eyes = FourEyes(platform.get if platform else lambda: None)
    definitions = MemoryStore() if store is None else store
    me = MemoryMeStore(definitions if isinstance(definitions, MemoryStore) else MemoryStore())
    return Services(
        monitor=monitor,
        sign_in=sign_in,
        exchange=exchange,
        access=access,
        store=definitions,
        four_eyes=four_eyes,
        limits=MemoryLimitStore() if limits is None else limits,
        sources=sources,
        evidence=MemoryEvidence() if evidence is None else evidence,
        ui=ui,
        outbox=trail if isinstance(trail, Outbox) else None,
        contract=Contract.from_file(SCHEMA_FILE),
        studio=Studio(lambda: catalog(studio_entry()), FakeGateway()) if studio is None else studio,
        public_url=PUBLIC,
        me=me,
        journal=journal,
        tasks=MemoryTaskStore(me.definitions, me),
        projects=MemoryProjectStore(me),
    )
