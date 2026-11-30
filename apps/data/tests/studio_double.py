"""Studio's side of the handover in the tests: a catalog entry and a gateway double.

`catalog()` is a platform catalog as the core renders it, with or without the
entry of Studio's gateway. `FakeGateway` stands in for `POST /api/v1/handover`
(modul-studio S-15 no. 2) and `POST /api/v1/build-requests` (RE-77): it
records every request and answers what the test set, by default
`201 {draft_id, draft_url}` and `202 {"state": "requested"}`. It checks
nothing itself; the tests check what Data sent.

`builder_entry()` is Studio's entry with its switcher surface (`ui[]` id
`studio`, `visible_for_roles` the roles that may build) and the declared
build request operation.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from papaia_kit.catalog import Catalog, content_hash, parse_services

STUDIO_ADDRESS = "https://studio-gateway:8443"
HANDOVER_URL = f"{STUDIO_ADDRESS}/api/v1/handover"
BUILD_REQUESTS_URL = f"{STUDIO_ADDRESS}/api/v1/build-requests"
BUILDERS = ["studio-author", "studio-admin"]
DRAFT_URL = "https://studio.example.invalid/handover/h-1?from=data:analysis:nach-region~1"


def studio_entry(**changes: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": "papaia-studio",
        "provider": "papaia-studio",
        "version": "0.1.0",
        "kind": "rest",
        "title": {"de": "Studio", "en": "Studio"},
        "identity": ["person"],
        "trust": "addon",
        "state": "running",
        "address": STUDIO_ADDRESS,
        "audience": "papaia-studio",
        "azp": ["papaia-data-ui"],
        "operations": [
            {
                "name": "handover",
                "version": 1,
                "title": {"de": "Übergabe aus Data", "en": "Handover from Data"},
                "via": "rest",
                "method": "POST",
                "path": "/api/v1/handover",
                "effect": "write",
                "retry": "idempotent",
                "input_schema": {"type": "object"},
                "output_schema": {"type": "object"},
                "data_class_max": "professional_secret",
                "resource": {"type": "studio.draft", "id_field": "draft_id"},
                "rights_check": "server",
            }
        ],
    }
    entry.update(changes)
    entry["content_hash"] = content_hash(entry)
    return entry


def build_request_operation() -> dict[str, Any]:
    return {
        "name": "request_build_right",
        "version": 1,
        "title": {"de": "Baurecht anfragen", "en": "Request build right"},
        "via": "rest",
        "method": "POST",
        "path": "/api/v1/build-requests",
        # A request to Studio's administrators, filed once per person and day.
        "effect": "send",
        "retry": "idempotent",
        "input_schema": {"type": "object"},
        "output_schema": {"type": "object"},
        "data_class_max": "internal",
        "rights_check": "server",
    }


def studio_surface(roles: list[str]) -> dict[str, Any]:
    return {
        "id": "studio",
        "title": {"de": "Studio", "en": "Studio"},
        "icon": "studio",
        "order": 30,
        "public_url": "https://studio.example.invalid/",
        "visible_for_roles": roles,
        "opens_in": "same_tab",
    }


def builder_entry(roles: list[str] | None = None, **changes: Any) -> dict[str, Any]:
    """Studio's entry with its surface for `roles` (default: the building roles)."""
    handover = studio_entry()["operations"][0]
    return studio_entry(
        ui=[studio_surface(BUILDERS if roles is None else roles)],
        operations=[handover, build_request_operation()],
        **changes,
    )


def catalog(*entries: Mapping[str, Any]) -> Catalog:
    document = {
        "format": "papaia.platform-services/1",
        "generated_at": "2026-11-23T08:00:00Z",
        "addon_api": 7,
        "identity": {
            "issuer": "https://auth.example.invalid/realms/papaia",
            "token_endpoint_internal": "https://keycloak:8443/realms/papaia/protocol/openid-connect/token",
            "jwks_uri_internal": "https://keycloak:8443/realms/papaia/protocol/openid-connect/certs",
        },
        "services": list(entries),
        "models": [],
    }
    return parse_services(json.dumps(document).encode())


class FakeGateway:
    """Studio's gateway: records each request, answers `reply`."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.reply: tuple[int, bytes] | OSError = (
            201,
            json.dumps({"draft_id": "d-1", "draft_url": DRAFT_URL}).encode(),
        )
        self.build_reply: tuple[int, bytes] | OSError = (
            202,
            json.dumps({"state": "requested"}).encode(),
        )

    def post_json(
        self, url: str, body: bytes, headers: Mapping[str, str], timeout: float
    ) -> tuple[int, bytes]:
        self.calls.append(
            {"url": url, "body": json.loads(body), "headers": dict(headers), "timeout": timeout}
        )
        reply = self.build_reply if url == BUILD_REQUESTS_URL else self.reply
        if isinstance(reply, OSError):
            raise reply
        return reply

    def refuse(self, status: int, code: str, error_class: str) -> None:
        envelope = {
            "type": f"https://schemas.papaia.dev/errors/{error_class}",
            "title": "Abgelehnt",
            "status": status,
            "code": code,
            "class": error_class,
            "message": "Die Übergabe wurde abgelehnt.",
            "hint": "Wenden Sie sich an die Verwaltung.",
            "correlation_id": "4f6c2a7e-1b3d-4e5f-8a9b-0c1d2e3f4a5b",
            "retryable": False,
        }
        self.reply = (status, json.dumps(envelope).encode())
