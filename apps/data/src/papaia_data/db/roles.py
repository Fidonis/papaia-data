"""The database role the service works with (DAT-25-A3, PLT-19-A6).

`data-db` knows two roles. The owner (`DATA_DB_USER`, the superuser the
database image creates) owns the schema `data`: it applies the migrations at
start and does nothing else. The service then works as `data_service`, which
is neither superuser nor owner of a table and member of no role. Migration
0007 creates it and gives it the rights it needs: reading and writing the
tables of Data, and for the audit outbox appending rows, counting the counter
up and releasing the front row after delivery (`data.release_audit_row`).
So with the service's credentials no audit row can be changed or deleted and
no trigger can be switched off or bypassed (`session_replication_role`,
`DISABLE TRIGGER` and `DROP TRIGGER` need superuser or owner rights).

At every start `prepare` sets the role's attributes and password again, so a
right added by hand is taken away. A membership in another role stops the
start instead (`ServiceRoleError`): through it the role could act as that
role. The password reaches the server only as a SCRAM-SHA-256 verifier,
never in clear text, so no statement log can hold it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from typing import Any, Final

__all__ = ["SERVICE_ROLE", "ServiceRoleError", "prepare", "scram_verifier"]

SERVICE_ROLE: Final = "data_service"
# Pool of the service plus the start-up check; more connections are refused.
CONNECTION_LIMIT: Final = 16
_ITERATIONS: Final = 4096
_ATTRIBUTES: Final = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS"
# Fixed statement text (no query assembled at runtime); a test keeps it in step with the
# constants above.
_ALTER_ROLE: Final = (
    "SELECT format('ALTER ROLE data_service WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE"
    " NOINHERIT NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 16 PASSWORD %L', $1::text)"
)


class ServiceRoleError(RuntimeError):
    """The service role has rights it must not have; the service does not start."""


def scram_verifier(password: str, salt: bytes | None = None) -> str:
    """The SCRAM-SHA-256 verifier PostgreSQL stores for `password` (RFC 7677)."""
    salt = secrets.token_bytes(16) if salt is None else salt
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    client_key = hmac.new(salted, b"Client Key", "sha256").digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", "sha256").digest()

    def b64(raw: bytes) -> str:
        return base64.b64encode(raw).decode("ascii")

    return f"SCRAM-SHA-256${_ITERATIONS}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


async def prepare(owner: Any, password: str) -> None:
    """Reset the service role with the owner's connection `owner`; after the migrations."""
    verifier = scram_verifier(password)
    # The verifier is quoted by the server; it holds base64, '$' and ':' only.
    statement = await owner.fetchval(_ALTER_ROLE, verifier)
    await owner.execute(statement)
    member_of = await owner.fetch(
        "SELECT pg_get_userbyid(roleid) AS name FROM pg_auth_members"
        " WHERE member = (SELECT oid FROM pg_roles WHERE rolname = $1)",
        SERVICE_ROLE,
    )
    if member_of:
        raise ServiceRoleError(f"{SERVICE_ROLE} is a member of another role; remove it by hand")
    owned = await owner.fetchval(
        "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " WHERE n.nspname = 'data' AND pg_get_userbyid(c.relowner) = $1",
        SERVICE_ROLE,
    )
    if owned:
        raise ServiceRoleError(f"{SERVICE_ROLE} owns objects of the schema data")
