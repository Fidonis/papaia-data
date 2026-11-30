"""Synthetic development realm `data-dev`: the four realm roles of Data (d&a 1.2).

The realm is built in code so that the role list has one source; the rendered
JSON with the generated passwords lands in `import/` (untracked).
"""

from __future__ import annotations

from typing import Any

REALM = "data-dev"
CLIENT_ID = "papaia-data"
CLI_CLIENT_ID = "papaia-data-dev-cli"
# Person tokens for the module live at most 300 seconds (SE-01).
TOKEN_LIFESPAN_S = 300

# The four realm roles of the manifest (d&a 1.2, RE-04).
ROLES: tuple[tuple[str, str], ...] = (
    ("data-member", "Data-Anwender: Kennzahlen abfragen, eigene Vorhaben"),
    ("data-author", "Data-Autor: Datensaetze und Kennzahlen anlegen"),
    ("data-reviewer", "Data-Pruefer: Kennzahlen pruefen"),
    ("data-admin", "Data-Verwalter: Quellen, Einstellungen, Zurueckziehen"),
)

# One synthetic person per role; names are invented, the pseudonym is stable.
USERS: tuple[tuple[str, str, str, str], ...] = (
    ("mia.member", "Mia", "Member", "data-member"),
    ("anton.author", "Anton", "Author", "data-author"),
    ("rita.reviewer", "Rita", "Reviewer", "data-reviewer"),
    ("adam.admin", "Adam", "Admin", "data-admin"),
)


def build(user_password: str, client_secret: str) -> dict[str, Any]:
    audience_mapper = {
        "name": "audience-papaia-data",
        "protocol": "openid-connect",
        "protocolMapper": "oidc-audience-mapper",
        "config": {
            "included.client.audience": CLIENT_ID,
            "access.token.claim": "true",
            "id.token.claim": "false",
        },
    }
    # The check chain reads module roles from the flat `roles` claim only
    # (PLT-14-A3), not from `realm_access`.
    roles_mapper = {
        "name": "realm-roles",
        "protocol": "openid-connect",
        "protocolMapper": "oidc-usermodel-realm-role-mapper",
        "config": {
            "claim.name": "roles",
            "multivalued": "true",
            "jsonType.label": "String",
            "access.token.claim": "true",
            "id.token.claim": "false",
            "userinfo.token.claim": "false",
        },
    }
    return {
        "realm": REALM,
        "enabled": True,
        "accessTokenLifespan": TOKEN_LIFESPAN_S,
        "sslRequired": "external",
        "roles": {"realm": [{"name": n, "description": d} for n, d in ROLES]},
        "clients": [
            {
                "clientId": CLIENT_ID,
                "name": "papaia Data API",
                "enabled": True,
                "publicClient": False,
                "secret": client_secret,
                "standardFlowEnabled": False,
                "directAccessGrantsEnabled": False,
                "serviceAccountsEnabled": False,
                "bearerOnly": False,
                "protocolMappers": [audience_mapper, roles_mapper],
            },
            {
                "clientId": CLI_CLIENT_ID,
                "name": "papaia Data dev CLI (password grant, development only)",
                "enabled": True,
                "publicClient": True,
                "standardFlowEnabled": False,
                "directAccessGrantsEnabled": True,
                "protocolMappers": [audience_mapper, roles_mapper],
            },
        ],
        "users": [
            {
                "username": username,
                "firstName": first,
                "lastName": last,
                "email": f"{username}@example.invalid",
                "emailVerified": True,
                "enabled": True,
                "credentials": [{"type": "password", "value": user_password, "temporary": False}],
                "realmRoles": [role],
                "attributes": {"pseudonym": [f"P-{2001 + i}"]},
            }
            for i, (username, first, last, role) in enumerate(USERS)
        ],
    }
