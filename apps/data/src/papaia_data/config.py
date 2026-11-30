"""Settings of the service `data`, read once from the environment at start.

Every variable is checked for type, length and form. An error names the
variable and the rule it breaks, never the value: a password or a mistyped
secret must not reach a log. An unknown variable with the prefix `DATA_` is
refused, so a misspelt name fails the start instead of being ignored.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from papaia_kit import data_classes

from papaia_data.db.roles import SERVICE_ROLE

PREFIX = "DATA_"
KNOWN = frozenset(
    {
        "DATA_DB_HOST",
        "DATA_DB_PORT",
        "DATA_DB_NAME",
        "DATA_DB_USER",
        "DATA_DB_PASSWORD",
        "DATA_DB_SERVICE_PASSWORD",
        "DATA_IDENTITY_URL",
        "DATA_IDENTITY_INTERNAL_URL",
        "DATA_PUBLIC_URL",
        "DATA_UI_KEY_FILE",
        "DATA_UI_JWKS_FILE",
        "DATA_AZP_ALLOWLIST_FILE",
        "DATA_CHAIN_KEY_FILE",
        "DATA_CHAIN_JWKS_FILE",
        "DATA_CATALOG_FILE",
        "DATA_HANDOVER_SCHEMA_FILE",
        *(
            "DATA_ERASURE_KEY_FILE",
            "DATA_ERASURE_TARGET_DIR",
            "DATA_ERASURE_LOCAL_DIR",
            "DATA_ERASURE_MIRROR_DIR",
        ),
        "DATA_LIMIT_PERSON_CONCURRENT",
        "DATA_LIMIT_PERSON_PER_MINUTE",
        "DATA_MODEL_URL",
        "DATA_MODEL_KEY_FILE",
        "DATA_AUDIT_CERT_FILE",
        "DATA_AUDIT_KEY_FILE",
        "DATA_AUDIT_CA_FILE",
        "DATA_AUDIT_URL",
        "DATA_EXPORT_CLASS_MAX",
        "DATA_LIFECYCLE_CERT_FILE",
        "DATA_LIFECYCLE_KEY_FILE",
        "DATA_LIFECYCLE_CA_FILE",
        "DATA_LIFECYCLE_CALLERS",
    }
)
# The erasure journal (papaia_data.me.journal): all three or none.
ERASURE_REQUIRED = ("DATA_ERASURE_KEY_FILE", "DATA_ERASURE_TARGET_DIR", "DATA_ERASURE_LOCAL_DIR")
# Client certificate of the platform PKI for the delivery of the audit to
# papaia-audit (mutual TLS, GV-01): certificate, key and CA, all or none.
# Without them the rows wait in the outbox of data-db until they are set.
AUDIT_FILES = ("DATA_AUDIT_CERT_FILE", "DATA_AUDIT_KEY_FILE", "DATA_AUDIT_CA_FILE")
DEFAULT_AUDIT_URL = "https://papaia-audit:8443/v1/ingest"
# The listener of the core start gate's lifecycle actions (papaia_data.lifecycle):
# Data's certificate and key of the platform PKI and the CA of its callers, all
# or none, only with the erasure journal. The callers are the common names of
# the client certificates served there.
LIFECYCLE_FILES = ("DATA_LIFECYCLE_CERT_FILE", "DATA_LIFECYCLE_KEY_FILE", "DATA_LIFECYCLE_CA_FILE")
DEFAULT_LIFECYCLE_CALLERS = ("papaia-lifecycle",)
MAX_LIFECYCLE_CALLERS = 8
DEFAULT_DB_PORT = 5432
MAX_HOST = 253
MAX_PORT = 65535
MAX_PASSWORD = 1024
MAX_URL = 2048
MAX_PATH = 1024
# Private key of the sign-in client `papaia-data-ui` (private_key_jwt) in the
# module's key volume, and the public key set the realm sync registers
# (`client_keys` of the manifest), in the add-on's configuration folder.
DEFAULT_UI_KEY_FILE = "/var/lib/papaia-data/keys/papaia-data-ui.pem"
DEFAULT_UI_JWKS_FILE = "/run/papaia-data/client-keys/papaia-data-ui.jwks.json"
# Allow list of the clients released for the audience papaia-data, written by
# the core's realm sync and mounted read-only (security 1.4, PLT-18).
DEFAULT_AZP_ALLOWLIST_FILE = "/run/papaia/security/azp-allowlist.json"
# Private key of the chain holder `papaia-data` (private_key_jwt) in the same
# key volume, and its public key set for the realm sync (`client_keys`).
DEFAULT_CHAIN_KEY_FILE = "/var/lib/papaia-data/keys/papaia-data.pem"
DEFAULT_CHAIN_JWKS_FILE = "/run/papaia-data/client-keys/papaia-data.jwks.json"
# The platform catalog the core renders, its folder mounted read-only (d&a 1.5
# no. 4, DAT-09): the only place Data learns about sources, and the source of
# the frame's module switcher and branding, and where Data finds Studio's
# handover endpoint (d&a 1.11; DAT-18-A5). A missing file is operation
# without a catalog.
DEFAULT_CATALOG_FILE = "/run/papaia/platform/services.json"
# The handover schema `schemas/data-handover-1.json`, copied into the image.
DEFAULT_HANDOVER_SCHEMA_FILE = "/opt/papaia-data/schemas/data-handover-1.json"

# The model gateway of the platform (architecture W-19): its internal address
# and the file with Data's module key (the core writes the key as
# PAPAIA_MODEL_KEY; compose hands it over as a secret file). No address: no
# model, the choice by hand only (DAT-01-A2).
DEFAULT_MODEL_KEY_FILE = "/run/secrets/data-model.key"

# Limits per person over every source (d&a 1.7): calls at the same time and
# calls in any minute. The annex values are the defaults; the upper bounds keep
# a typo from switching the protection off.
DEFAULT_PERSON_CONCURRENT = 2
MAX_PERSON_CONCURRENT = 4
DEFAULT_PERSON_PER_MINUTE = 60
MAX_PERSON_PER_MINUTE = 600

# The highest data class an analysis may have to be exported as CSV (DAT-24-A4,
# d&a 1.14): set by the administration of the installation; above it the
# export is not offered and the API answers 403. The default admits nothing
# above `internal`.
DEFAULT_EXPORT_CLASS_MAX = "internal"

_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_HOST = re.compile(rf"{_LABEL}(?:\.{_LABEL})*")
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_PORT = re.compile(r"[0-9]{1,5}")
_CONTROL = re.compile(r"[\x00-\x20\x7f]")
_PASSWORD_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_PRINTABLE = re.compile(r"[\x20-\x7e]+")
_PATH = re.compile(r"(/[A-Za-z0-9._-]{1,128}){1,16}")
_SERVICE_NAME = re.compile(r"[a-z][a-z0-9-]{0,62}")
# Values that .env.example and the install prompts use before a value is set.
_UNSET = ("GENERATE_", "CHANGE_ME")


class ConfigError(ValueError):
    """The environment does not describe a valid configuration."""


@dataclass(frozen=True)
class Settings:
    db_host: str
    db_port: int
    db_name: str
    # Owner of the schema `data`: applies the migrations at start, nothing else.
    db_user: str
    db_password: str = field(repr=False)
    # Password of the role the service works with (`data_service`, DAT-25-A3);
    # set by the owner at every start.
    db_service_password: str = field(repr=False)
    # Issuer exactly as published in the discovery document and in tokens: the
    # browser-facing address. It is compared, never rewritten.
    identity_url: str
    # Browser-facing https address of Data (host key `data`), without a
    # trailing slash. The sign-in callback and the cookies belong to it.
    public_url: str
    # Address under which the service reaches the same issuer inside the stack
    # (bundled identity service: https://keycloak:8443/realms/<realm> on
    # data-net). None: the issuer address itself is used (external provider).
    identity_internal_url: str | None = None
    ui_key_file: str = DEFAULT_UI_KEY_FILE
    ui_jwks_file: str = DEFAULT_UI_JWKS_FILE
    azp_allowlist_file: str = DEFAULT_AZP_ALLOWLIST_FILE
    chain_key_file: str = DEFAULT_CHAIN_KEY_FILE
    chain_jwks_file: str = DEFAULT_CHAIN_JWKS_FILE
    catalog_file: str = DEFAULT_CATALOG_FILE
    handover_schema_file: str = DEFAULT_HANDOVER_SCHEMA_FILE
    # Erasure journal: the installation key `erasure-hmac`, the journal folder
    # of the backup target, the local copy and an optional mirror. None:
    # standalone, no journal.
    erasure_key_file: str | None = None
    erasure_target_dir: str | None = None
    erasure_local_dir: str | None = None
    erasure_mirror_dir: str | None = None
    person_concurrent: int = DEFAULT_PERSON_CONCURRENT
    person_per_minute: int = DEFAULT_PERSON_PER_MINUTE
    # Address of the model gateway's chat interface, e.g. http://litellm:4000/v1;
    # None: suggestions are off.
    model_url: str | None = None
    model_key_file: str = DEFAULT_MODEL_KEY_FILE
    # Certificate, key and CA file of the audit delivery; None: not delivered.
    audit_files: tuple[str, str, str] | None = None
    audit_url: str = DEFAULT_AUDIT_URL
    export_class_max: str = DEFAULT_EXPORT_CLASS_MAX
    # Certificate, key and CA file of the lifecycle listener; None: it does not run.
    lifecycle_files: tuple[str, str, str] | None = None
    lifecycle_callers: tuple[str, ...] = DEFAULT_LIFECYCLE_CALLERS

    @property
    def redirect_uri(self) -> str:
        """Callback of the code flow of `papaia-data-ui`."""
        return f"{self.public_url}/auth/callback"

    @property
    def discovery_url(self) -> str:
        """Where the discovery document of the issuer is fetched from."""
        base = self.identity_internal_url or self.identity_url
        return f"{base.rstrip('/')}/.well-known/openid-configuration"

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> Settings:
        unknown = sorted(k for k in env if k.startswith(PREFIX) and k not in KNOWN)
        if unknown:
            raise ConfigError(f"unknown variable: {', '.join(unknown)}")
        erasure = _erasure(env)
        return cls(
            db_host=_host(env, "DATA_DB_HOST"),
            db_port=_port(env, "DATA_DB_PORT"),
            db_name=_identifier(env, "DATA_DB_NAME"),
            db_user=_owner(env),
            db_password=_password(env, "DATA_DB_PASSWORD"),
            db_service_password=_service_password(env),
            identity_url=_url(env, "DATA_IDENTITY_URL"),
            identity_internal_url=(
                _url(env, "DATA_IDENTITY_INTERNAL_URL")
                if env.get("DATA_IDENTITY_INTERNAL_URL")
                else None
            ),
            public_url=_public_url(env, "DATA_PUBLIC_URL"),
            ui_key_file=_path(env, "DATA_UI_KEY_FILE", DEFAULT_UI_KEY_FILE),
            ui_jwks_file=_path(env, "DATA_UI_JWKS_FILE", DEFAULT_UI_JWKS_FILE),
            azp_allowlist_file=_path(env, "DATA_AZP_ALLOWLIST_FILE", DEFAULT_AZP_ALLOWLIST_FILE),
            chain_key_file=_path(env, "DATA_CHAIN_KEY_FILE", DEFAULT_CHAIN_KEY_FILE),
            chain_jwks_file=_path(env, "DATA_CHAIN_JWKS_FILE", DEFAULT_CHAIN_JWKS_FILE),
            catalog_file=_path(env, "DATA_CATALOG_FILE", DEFAULT_CATALOG_FILE),
            handover_schema_file=_path(
                env, "DATA_HANDOVER_SCHEMA_FILE", DEFAULT_HANDOVER_SCHEMA_FILE
            ),
            erasure_key_file=erasure[0],
            erasure_target_dir=erasure[1],
            erasure_local_dir=erasure[2],
            erasure_mirror_dir=erasure[3],
            person_concurrent=_count(
                env,
                "DATA_LIMIT_PERSON_CONCURRENT",
                DEFAULT_PERSON_CONCURRENT,
                MAX_PERSON_CONCURRENT,
            ),
            person_per_minute=_count(
                env,
                "DATA_LIMIT_PERSON_PER_MINUTE",
                DEFAULT_PERSON_PER_MINUTE,
                MAX_PERSON_PER_MINUTE,
            ),
            model_url=_url(env, "DATA_MODEL_URL") if env.get("DATA_MODEL_URL") else None,
            model_key_file=_path(env, "DATA_MODEL_KEY_FILE", DEFAULT_MODEL_KEY_FILE),
            audit_files=_audit_files(env),
            audit_url=_audit_url(env),
            export_class_max=_data_class(env, "DATA_EXPORT_CLASS_MAX", DEFAULT_EXPORT_CLASS_MAX),
            lifecycle_files=_lifecycle_files(env, journal=erasure[0] is not None),
            lifecycle_callers=_lifecycle_callers(env),
        )


def _data_class(env: Mapping[str, str], key: str, default: str) -> str:
    raw = env.get(key, "")
    if not raw:
        return default
    try:
        return data_classes.parse(raw).id
    except data_classes.UnknownDataClassError:
        raise ConfigError(f"{key} must name a class of the data class scale") from None


def _required(env: Mapping[str, str], key: str) -> str:
    value = env.get(key)
    if value is None:
        raise ConfigError(f"{key}: not set")
    return value


def _host(env: Mapping[str, str], key: str) -> str:
    value = _required(env, key)
    if len(value) > MAX_HOST or not _HOST.fullmatch(value):
        raise ConfigError(f"{key}: not a host name or address")
    return value


def _port(env: Mapping[str, str], key: str) -> int:
    value = env.get(key)
    if value is None:
        return DEFAULT_DB_PORT
    if not _PORT.fullmatch(value) or not 1 <= int(value) <= MAX_PORT:
        raise ConfigError(f"{key}: not a port between 1 and {MAX_PORT}")
    return int(value)


def _count(env: Mapping[str, str], key: str, default: int, upper: int) -> int:
    value = env.get(key)
    if value is None or value == "":
        return default
    if not _PORT.fullmatch(value) or not 1 <= int(value) <= upper:
        raise ConfigError(f"{key}: a whole number from 1 to {upper}")
    return int(value)


def _identifier(env: Mapping[str, str], key: str) -> str:
    value = _required(env, key)
    if not _IDENTIFIER.fullmatch(value):
        raise ConfigError(f"{key}: lower case letters, digits and _, at most 63 characters")
    return value


def _password(env: Mapping[str, str], key: str) -> str:
    value = _required(env, key)
    if not value or len(value) > MAX_PASSWORD:
        raise ConfigError(f"{key}: between 1 and {MAX_PASSWORD} characters")
    if _PASSWORD_CONTROL.search(value):
        raise ConfigError(f"{key}: contains a control character")
    if value.startswith(_UNSET):
        raise ConfigError(f"{key}: still the placeholder of .env.example")
    return value


def _owner(env: Mapping[str, str]) -> str:
    value = _identifier(env, "DATA_DB_USER")
    if value == SERVICE_ROLE:
        raise ConfigError("DATA_DB_USER: must name the owner of the schema, not the service role")
    return value


def _service_password(env: Mapping[str, str]) -> str:
    key = "DATA_DB_SERVICE_PASSWORD"
    value = _password(env, key)
    # Printable ASCII: the start stores it as a SCRAM verifier, which is
    # computed here without the normalisation PostgreSQL applies to others.
    if not _PRINTABLE.fullmatch(value):
        raise ConfigError(f"{key}: printable ASCII characters only")
    if value == env.get("DATA_DB_PASSWORD"):
        raise ConfigError(f"{key}: must differ from DATA_DB_PASSWORD")
    return value


def _url(env: Mapping[str, str], key: str) -> str:
    value = _required(env, key)
    if len(value) > MAX_URL or _CONTROL.search(value):
        raise ConfigError(f"{key}: not a URL")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ConfigError(f"{key}: not a URL") from None
    if parts.scheme not in ("http", "https"):
        raise ConfigError(f"{key}: must use http or https")
    if not parts.hostname or not _HOST.fullmatch(parts.hostname):
        raise ConfigError(f"{key}: names no host")
    if "@" in parts.netloc:
        raise ConfigError(f"{key}: must not carry user information")
    if parts.query or parts.fragment or value.endswith(("?", "#")):
        raise ConfigError(f"{key}: must not carry a query or a fragment")
    if port == 0:
        raise ConfigError(f"{key}: not a port between 1 and {MAX_PORT}")
    return value


def _public_url(env: Mapping[str, str], key: str) -> str:
    value = _url(env, key)
    parts = urlsplit(value)
    # Session cookies are `Secure` and `__Host-` prefixed: https only, and the
    # whole host belongs to Data (no path prefix).
    if parts.scheme != "https":
        raise ConfigError(f"{key}: must use https")
    if parts.path not in ("", "/"):
        raise ConfigError(f"{key}: must not carry a path")
    return value.rstrip("/")


def _path(env: Mapping[str, str], key: str, default: str) -> str:
    value = env.get(key) or default
    if len(value) > MAX_PATH or not _PATH.fullmatch(value):
        raise ConfigError(f"{key}: not an absolute path of letters, digits, '.', '_' and '-'")
    if any(part in (".", "..") for part in value.split("/")):
        raise ConfigError(f"{key}: must not contain '.' or '..' segments")
    return value


def _audit_files(env: Mapping[str, str]) -> tuple[str, str, str] | None:
    given = [key for key in AUDIT_FILES if env.get(key)]
    if not given:
        return None
    if len(given) != len(AUDIT_FILES):
        raise ConfigError(f"{', '.join(AUDIT_FILES)}: belong together, set all or none")
    cert, key, ca = (_path(env, name, "") for name in AUDIT_FILES)
    return cert, key, ca


def _audit_url(env: Mapping[str, str]) -> str:
    key = "DATA_AUDIT_URL"
    if not env.get(key):
        return DEFAULT_AUDIT_URL
    value = _url(env, key)
    parts = urlsplit(value)
    if parts.scheme != "https":
        raise ConfigError(f"{key}: must use https")
    return value


def _erasure(env: Mapping[str, str]) -> tuple[str | None, str | None, str | None, str | None]:
    given = [key for key in ERASURE_REQUIRED if env.get(key)]
    mirror = env.get("DATA_ERASURE_MIRROR_DIR")
    if not given:
        if mirror:
            raise ConfigError("DATA_ERASURE_MIRROR_DIR: needs the erasure journal variables")
        return None, None, None, None
    missing = [key for key in ERASURE_REQUIRED if key not in given]
    if missing:
        raise ConfigError(f"{', '.join(missing)}: needed together with {', '.join(given)}")
    key, target, local = (_path(env, name, "") for name in ERASURE_REQUIRED)
    return key, target, local, _path(env, "DATA_ERASURE_MIRROR_DIR", "") if mirror else None


def _lifecycle_files(env: Mapping[str, str], *, journal: bool) -> tuple[str, str, str] | None:
    given = [key for key in LIFECYCLE_FILES if env.get(key)]
    if not given:
        return None
    if len(given) != len(LIFECYCLE_FILES):
        raise ConfigError(f"{', '.join(LIFECYCLE_FILES)}: belong together, set all or none")
    if not journal:
        raise ConfigError(f"{', '.join(LIFECYCLE_FILES)}: need the erasure journal variables")
    cert, key, ca = (_path(env, name, "") for name in LIFECYCLE_FILES)
    return cert, key, ca


def _lifecycle_callers(env: Mapping[str, str]) -> tuple[str, ...]:
    key = "DATA_LIFECYCLE_CALLERS"
    raw = env.get(key)
    if raw is None:
        return DEFAULT_LIFECYCLE_CALLERS
    names = raw.split(",")
    if not 1 <= len(names) <= MAX_LIFECYCLE_CALLERS or not all(
        _SERVICE_NAME.fullmatch(name) for name in names
    ):
        raise ConfigError(
            f"{key}: 1 to {MAX_LIFECYCLE_CALLERS} service names (a-z, 0-9, '-'), comma separated"
        )
    return tuple(names)
