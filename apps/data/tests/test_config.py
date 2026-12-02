"""Settings of the service `data`, read once from the environment at start."""

from __future__ import annotations

import pytest

from papaia_data.config import ConfigError, Settings

PASSWORD = "s3cr3t-value-for-tests-only"
SERVICE_PASSWORD = "s3rv1ce-value-for-tests-only"
VALID = {
    "DATA_DB_HOST": "data-db",
    "DATA_DB_NAME": "data",
    "DATA_DB_USER": "data",
    "DATA_DB_PASSWORD": PASSWORD,
    "DATA_DB_SERVICE_PASSWORD": SERVICE_PASSWORD,
    "DATA_IDENTITY_URL": "https://auth.example.invalid/realms/papaia",
    "DATA_PUBLIC_URL": "https://data.example.invalid",
}


def _env(**changes: str | None) -> dict[str, str]:
    env = {"PATH": "/usr/bin", "HOME": "/nonexistent", **VALID}
    for key, value in changes.items():
        if value is None:
            env.pop(key, None)
        else:
            env[key] = value
    return env


def test_reads_a_complete_environment() -> None:
    settings = Settings.from_env(_env())
    assert settings.db_host == "data-db"
    assert settings.db_port == 5432
    assert settings.db_name == "data"
    assert settings.db_user == "data"
    assert settings.db_password == PASSWORD
    # The service works as its own role; the owner only applies migrations.
    assert settings.db_service_password == SERVICE_PASSWORD
    assert SERVICE_PASSWORD not in repr(settings)
    assert settings.identity_url == "https://auth.example.invalid/realms/papaia"
    # Without an internal address the issuer itself is asked.
    assert settings.identity_internal_url is None
    assert settings.discovery_url == (
        "https://auth.example.invalid/realms/papaia/.well-known/openid-configuration"
    )


@pytest.mark.parametrize("value", [None, ""])
def test_the_internal_identity_address_is_optional(value: str | None) -> None:
    settings = Settings.from_env(_env(DATA_IDENTITY_INTERNAL_URL=value))
    assert settings.identity_internal_url is None


def test_the_discovery_document_is_fetched_over_the_internal_address() -> None:
    settings = Settings.from_env(
        _env(DATA_IDENTITY_INTERNAL_URL="https://keycloak:8443/realms/papaia")
    )
    # The issuer stays the public address; only the fetch goes elsewhere.
    assert settings.identity_url == "https://auth.example.invalid/realms/papaia"
    assert settings.discovery_url == (
        "https://keycloak:8443/realms/papaia/.well-known/openid-configuration"
    )


def test_an_issuer_with_a_trailing_slash_is_kept_as_published() -> None:
    settings = Settings.from_env(
        _env(
            DATA_IDENTITY_URL="https://auth.example.invalid/tenant/",
            DATA_IDENTITY_INTERNAL_URL="https://idp.internal.invalid/tenant/",
        )
    )
    assert settings.identity_url == "https://auth.example.invalid/tenant/"
    assert settings.discovery_url == (
        "https://idp.internal.invalid/tenant/.well-known/openid-configuration"
    )


def test_the_password_never_appears_in_the_representation() -> None:
    assert PASSWORD not in repr(Settings.from_env(_env()))


def test_port_can_be_set() -> None:
    assert Settings.from_env(_env(DATA_DB_PORT="15432")).db_port == 15432


@pytest.mark.parametrize(
    "key",
    [
        "DATA_DB_HOST",
        "DATA_DB_NAME",
        "DATA_DB_USER",
        "DATA_DB_PASSWORD",
        "DATA_DB_SERVICE_PASSWORD",
        "DATA_IDENTITY_URL",
    ],
)
def test_a_missing_variable_is_named(key: str) -> None:
    with pytest.raises(ConfigError, match=key):
        Settings.from_env(_env(**{key: None}))


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("DATA_DB_HOST", "data db"),
        ("DATA_DB_HOST", "-data"),
        ("DATA_DB_HOST", "a" * 254),
        ("DATA_DB_PORT", "0"),
        ("DATA_DB_PORT", "65536"),
        ("DATA_DB_PORT", "54x"),
        ("DATA_DB_NAME", "data;drop"),
        ("DATA_DB_NAME", "x" * 64),
        ("DATA_DB_USER", "Data User"),
        ("DATA_DB_PASSWORD", ""),
        ("DATA_DB_PASSWORD", "GENERATE_SECRET"),
        ("DATA_DB_PASSWORD", "CHANGE_ME"),
        ("DATA_DB_PASSWORD", "x" * 1025),
        ("DATA_DB_PASSWORD", "line\nbreak"),
        ("DATA_DB_SERVICE_PASSWORD", ""),
        ("DATA_DB_SERVICE_PASSWORD", "GENERATE_SECRET"),
        ("DATA_DB_SERVICE_PASSWORD", "x" * 1025),
        ("DATA_DB_SERVICE_PASSWORD", PASSWORD),
        ("DATA_DB_USER", "data_service"),
        ("DATA_IDENTITY_URL", "ftp://auth.example.invalid/realms/papaia"),
        ("DATA_IDENTITY_URL", "https://user:pw@auth.example.invalid/realms/papaia"),
        ("DATA_IDENTITY_URL", "https://auth.example.invalid/realms/papaia?x=1"),
        ("DATA_IDENTITY_URL", "https://auth.example.invalid/realms/papaia#x"),
        ("DATA_IDENTITY_URL", "https://auth.example.invalid/realms/papaia\n"),
        ("DATA_IDENTITY_URL", "https:///realms/papaia"),
        ("DATA_IDENTITY_URL", "CHANGE_ME"),
        ("DATA_IDENTITY_INTERNAL_URL", "ftp://keycloak:8443/realms/papaia"),
        ("DATA_IDENTITY_INTERNAL_URL", "https://user:pw@keycloak:8443/realms/papaia"),
        ("DATA_IDENTITY_INTERNAL_URL", "https://keycloak:8443/realms/papaia?x=1"),
        ("DATA_IDENTITY_INTERNAL_URL", "https://keycloak:0/realms/papaia"),
        ("DATA_IDENTITY_INTERNAL_URL", "CHANGE_ME"),
    ],
)
def test_an_invalid_value_is_refused_without_echoing_it(key: str, value: str) -> None:
    with pytest.raises(ConfigError) as caught:
        Settings.from_env(_env(**{key: value}))
    assert key in str(caught.value)
    if value:
        assert value not in str(caught.value)


def test_an_unknown_data_variable_is_refused() -> None:
    with pytest.raises(ConfigError, match="DATA_DB_PASWORD"):
        Settings.from_env(_env(DATA_DB_PASWORD="typo"))


def test_sign_in_settings_default_to_the_key_volume_and_the_config_folder() -> None:
    settings = Settings.from_env(_env())
    assert settings.public_url == "https://data.example.invalid"
    assert settings.redirect_uri == "https://data.example.invalid/auth/callback"
    assert settings.ui_key_file == "/var/lib/papaia-data/keys/papaia-data-ui.pem"
    assert settings.ui_jwks_file == "/run/papaia-data/client-keys/papaia-data-ui.jwks.json"


def test_allow_list_defaults_to_the_security_folder_of_the_core() -> None:
    settings = Settings.from_env(_env())
    assert settings.azp_allowlist_file == "/run/papaia/security/azp-allowlist.json"
    custom = Settings.from_env(_env(DATA_AZP_ALLOWLIST_FILE="/run/other/list.json"))
    assert custom.azp_allowlist_file == "/run/other/list.json"


@pytest.mark.parametrize("value", ["relative.json", "/run/../etc/passwd", "/run/a b.json"])
def test_allow_list_path_is_absolute_and_plain(value: str) -> None:
    with pytest.raises(ConfigError, match="DATA_AZP_ALLOWLIST_FILE"):
        Settings.from_env(_env(DATA_AZP_ALLOWLIST_FILE=value))


def test_catalog_defaults_to_the_mounted_platform_folder() -> None:
    settings = Settings.from_env(_env())
    assert settings.catalog_file == "/run/papaia/platform/services.json"
    custom = Settings.from_env(_env(DATA_CATALOG_FILE="/run/other/services.json"))
    assert custom.catalog_file == "/run/other/services.json"
    with pytest.raises(ConfigError, match="DATA_CATALOG_FILE"):
        Settings.from_env(_env(DATA_CATALOG_FILE="/run/../etc/passwd"))


def test_public_address_drops_a_trailing_slash() -> None:
    settings = Settings.from_env(_env(DATA_PUBLIC_URL="https://data.example.invalid/"))
    assert settings.public_url == "https://data.example.invalid"


@pytest.mark.parametrize(
    ("value", "rule"),
    [
        (None, "not set"),
        ("http://data.example.invalid", "https"),
        ("https://data.example.invalid/data", "path"),
        ("https://data.example.invalid/?a=1", "query"),
        ("https://user@data.example.invalid", "user information"),
        ("data.example.invalid", "http or https"),
    ],
)
def test_public_address_is_an_https_origin(value: str | None, rule: str) -> None:
    with pytest.raises(ConfigError, match=rule) as refused:
        Settings.from_env(_env(DATA_PUBLIC_URL=value))
    assert "DATA_PUBLIC_URL" in str(refused.value)


@pytest.mark.parametrize(
    "key",
    [
        "DATA_UI_KEY_FILE",
        "DATA_UI_JWKS_FILE",
        "DATA_CHAIN_KEY_FILE",
        "DATA_CHAIN_JWKS_FILE",
        "DATA_CATALOG_FILE",
    ],
)
@pytest.mark.parametrize(
    "value",
    ["relative/key.pem", "/keys/../etc/passwd", "/keys/./k.pem", "/keys/k pem", "/" + "a" * 1100],
)
def test_key_paths_are_absolute_and_plain(key: str, value: str) -> None:
    with pytest.raises(ConfigError, match=key):
        Settings.from_env(_env(**{key: value}))


def test_key_paths_can_be_set() -> None:
    settings = Settings.from_env(
        _env(DATA_UI_KEY_FILE="/secrets/ui.pem", DATA_UI_JWKS_FILE="/out/ui.jwks.json")
    )
    assert settings.ui_key_file == "/secrets/ui.pem"
    assert settings.ui_jwks_file == "/out/ui.jwks.json"


def test_chain_holder_key_and_catalog_default_to_the_volume_and_the_platform_folder() -> None:
    settings = Settings.from_env(_env())
    assert settings.chain_key_file == "/var/lib/papaia-data/keys/papaia-data.pem"
    assert settings.chain_jwks_file == "/run/papaia-data/client-keys/papaia-data.jwks.json"
    assert settings.catalog_file == "/run/papaia/platform/services.json"
    custom = Settings.from_env(
        _env(
            DATA_CHAIN_KEY_FILE="/secrets/chain.pem",
            DATA_CHAIN_JWKS_FILE="/out/chain.jwks.json",
            DATA_CATALOG_FILE="/etc/catalog/services.json",
        )
    )
    assert custom.chain_key_file == "/secrets/chain.pem"
    assert custom.chain_jwks_file == "/out/chain.jwks.json"
    assert custom.catalog_file == "/etc/catalog/services.json"


def test_handover_settings_default_to_the_image_and_the_catalog_of_the_core() -> None:
    settings = Settings.from_env(_env())
    assert settings.handover_schema_file == "/opt/papaia-data/schemas/data-handover-1.json"
    assert settings.catalog_file == "/run/papaia/platform/services.json"
    custom = Settings.from_env(
        _env(DATA_HANDOVER_SCHEMA_FILE="/srv/schema.json", DATA_CATALOG_FILE="/srv/services.json")
    )
    assert (custom.handover_schema_file, custom.catalog_file) == (
        "/srv/schema.json",
        "/srv/services.json",
    )


@pytest.mark.parametrize("key", ["DATA_HANDOVER_SCHEMA_FILE", "DATA_CATALOG_FILE"])
@pytest.mark.parametrize("value", ["relative.json", "/run/../etc/passwd", "/run/a b.json"])
def test_handover_paths_are_absolute_and_plain(key: str, value: str) -> None:
    with pytest.raises(ConfigError, match=key):
        Settings.from_env(_env(**{key: value}))


# --- erasure journal (papaia_data.me.journal) ----------------------------------------

JOURNAL = {
    "DATA_ERASURE_KEY_FILE": "/run/secrets/erasure-hmac",
    "DATA_ERASURE_TARGET_DIR": "/var/lib/papaia-backup/erasure-journal",
    "DATA_ERASURE_LOCAL_DIR": "/var/lib/papaia-erasure",
}


def test_without_journal_variables_there_is_no_journal() -> None:
    settings = Settings.from_env(_env())
    assert settings.erasure_key_file is None
    assert settings.erasure_target_dir is None
    assert settings.erasure_local_dir is None
    assert settings.erasure_mirror_dir is None


def test_the_journal_takes_its_three_places_and_an_optional_mirror() -> None:
    settings = Settings.from_env(_env(**JOURNAL, DATA_ERASURE_MIRROR_DIR="/mnt/mirror"))
    assert settings.erasure_key_file == "/run/secrets/erasure-hmac"
    assert settings.erasure_target_dir == "/var/lib/papaia-backup/erasure-journal"
    assert settings.erasure_local_dir == "/var/lib/papaia-erasure"
    assert settings.erasure_mirror_dir == "/mnt/mirror"


@pytest.mark.parametrize("missing", sorted(JOURNAL))
def test_the_journal_needs_all_three_places(missing: str) -> None:
    given = {k: v for k, v in JOURNAL.items() if k != missing}
    with pytest.raises(ConfigError, match=missing):
        Settings.from_env(_env(**given))


def test_a_mirror_alone_is_refused() -> None:
    with pytest.raises(ConfigError, match="DATA_ERASURE_MIRROR_DIR"):
        Settings.from_env(_env(DATA_ERASURE_MIRROR_DIR="/mnt/mirror"))


def test_a_journal_path_must_be_absolute_and_plain() -> None:
    with pytest.raises(ConfigError, match="DATA_ERASURE_LOCAL_DIR"):
        Settings.from_env(_env(**{**JOURNAL, "DATA_ERASURE_LOCAL_DIR": "relative/dir"}))


def test_person_limits_default_to_the_annex_values() -> None:
    """d&a 1.7: two calls at the same time and 60 per minute per person."""
    settings = Settings.from_env(_env())
    assert (settings.person_concurrent, settings.person_per_minute) == (2, 60)
    custom = Settings.from_env(
        _env(DATA_LIMIT_PERSON_CONCURRENT="1", DATA_LIMIT_PERSON_PER_MINUTE="5")
    )
    assert (custom.person_concurrent, custom.person_per_minute) == (1, 5)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("DATA_LIMIT_PERSON_CONCURRENT", "0"),
        ("DATA_LIMIT_PERSON_CONCURRENT", "5"),
        ("DATA_LIMIT_PERSON_CONCURRENT", "two"),
        ("DATA_LIMIT_PERSON_PER_MINUTE", "601"),
        ("DATA_LIMIT_PERSON_PER_MINUTE", "-1"),
        ("DATA_LIMIT_PERSON_PER_MINUTE", " 60"),
    ],
)
def test_person_limits_are_bounded(key: str, value: str) -> None:
    with pytest.raises(ConfigError, match=key):
        Settings.from_env(_env(**{key: value}))


# --- delivery of the audit (DAT-25, GV-01) -------------------------------------------

_AUDIT_CLIENT = {"DATA_AUDIT_CLIENT_DIR": "/run/papaia-data/audit/client"}


def test_without_the_audit_client_folder_the_audit_is_not_delivered() -> None:
    settings = Settings.from_env(_env())
    assert settings.audit_client_dir is None
    assert settings.audit_url == "https://papaia-audit:8443/v1/ingest"


def test_the_audit_client_certificate_is_read_from_one_folder() -> None:
    """The copy of the core's folder infra/audit/clients/papaia-data; the files
    themselves are read at each delivery, so their absence is no error here."""
    settings = Settings.from_env(_env(**_AUDIT_CLIENT))
    assert settings.audit_client_dir == "/run/papaia-data/audit/client"


@pytest.mark.parametrize(
    "name", ["DATA_AUDIT_CERT_FILE", "DATA_AUDIT_KEY_FILE", "DATA_AUDIT_CA_FILE"]
)
def test_the_three_file_settings_of_the_platform_pki_are_gone(name: str) -> None:
    # papaia-audit takes no certificate of the platform PKI; a leftover
    # variable fails the start instead of being ignored.
    with pytest.raises(ConfigError, match=name):
        Settings.from_env(_env(**{name: "/run/papaia/pki/papaia-data/data/client.crt"}))


@pytest.mark.parametrize(
    "url",
    ["http://papaia-audit:8080/v1/ingest", "https://user@papaia-audit/v1/ingest", "papaia-audit"],
)
def test_the_audit_is_only_delivered_over_https(url: str) -> None:
    with pytest.raises(ConfigError, match="DATA_AUDIT_URL"):
        Settings.from_env(_env(DATA_AUDIT_URL=url, **_AUDIT_CLIENT))


def test_a_relative_audit_client_folder_is_refused() -> None:
    with pytest.raises(ConfigError, match="DATA_AUDIT_CLIENT_DIR"):
        Settings.from_env(_env(DATA_AUDIT_CLIENT_DIR="audit/client"))


def test_the_export_limit_is_a_class_of_the_scale() -> None:
    """DAT-24-A4: the class the administration admits for the CSV export."""
    assert Settings.from_env(_env()).export_class_max == "internal"
    chosen = Settings.from_env(_env(DATA_EXPORT_CLASS_MAX="personal"))
    assert chosen.export_class_max == "personal"
    for wrong in ("geheim", "Internal", " internal"):
        with pytest.raises(ConfigError, match="DATA_EXPORT_CLASS_MAX"):
            Settings.from_env(_env(DATA_EXPORT_CLASS_MAX=wrong))


def test_without_a_model_address_suggestions_are_off() -> None:
    """DAT-01-A2: no model gateway configured is a normal state, not an error."""
    for value in (None, ""):
        settings = Settings.from_env(_env(DATA_MODEL_URL=value))
        assert settings.model_url is None
    assert Settings.from_env(_env()).model_key_file == "/run/secrets/data-model.key"


def test_the_model_gateway_address_and_key_file_are_read() -> None:
    settings = Settings.from_env(
        _env(DATA_MODEL_URL="http://litellm:4000/v1", DATA_MODEL_KEY_FILE="/run/secrets/key")
    )
    assert settings.model_url == "http://litellm:4000/v1"
    assert settings.model_key_file == "/run/secrets/key"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("DATA_MODEL_URL", "ftp://litellm:4000/v1"),
        ("DATA_MODEL_URL", "http://user:pw@litellm:4000/v1"),
        ("DATA_MODEL_URL", "http://litellm:4000/v1?key=x"),
        ("DATA_MODEL_KEY_FILE", "relative/key"),
        ("DATA_MODEL_KEY_FILE", "/run/../etc/key"),
    ],
)
def test_a_bad_model_setting_is_refused_without_echoing_it(key: str, value: str) -> None:
    with pytest.raises(ConfigError, match=key) as refused:
        Settings.from_env(_env(**{key: value}))
    assert value not in str(refused.value)


# --- listener of the core's lifecycle actions (papaia_data.lifecycle) ------------

LIFECYCLE = {
    "DATA_LIFECYCLE_CERT_FILE": "/run/papaia-data/tls/tls.crt",
    "DATA_LIFECYCLE_KEY_FILE": "/run/papaia-data/tls/tls.key",
    "DATA_LIFECYCLE_CA_FILE": "/run/papaia-data/tls/ca.crt",
}


def test_without_certificate_there_is_no_lifecycle_listener() -> None:
    settings = Settings.from_env(_env(**JOURNAL))
    assert settings.lifecycle_files is None
    assert settings.lifecycle_callers == ("papaia-lifecycle",)


def test_the_lifecycle_listener_takes_three_files_and_the_callers() -> None:
    settings = Settings.from_env(
        _env(**JOURNAL, **LIFECYCLE, DATA_LIFECYCLE_CALLERS="papaia-lifecycle,papaia-replay")
    )
    assert settings.lifecycle_files == (
        "/run/papaia-data/tls/tls.crt",
        "/run/papaia-data/tls/tls.key",
        "/run/papaia-data/tls/ca.crt",
    )
    assert settings.lifecycle_callers == ("papaia-lifecycle", "papaia-replay")


@pytest.mark.parametrize("missing", sorted(LIFECYCLE))
def test_the_lifecycle_files_belong_together(missing: str) -> None:
    given = {k: v for k, v in LIFECYCLE.items() if k != missing}
    with pytest.raises(ConfigError, match="set all or none"):
        Settings.from_env(_env(**JOURNAL, **given))


def test_the_lifecycle_listener_needs_the_journal() -> None:
    with pytest.raises(ConfigError, match="DATA_LIFECYCLE_CERT_FILE"):
        Settings.from_env(_env(**LIFECYCLE))


@pytest.mark.parametrize(
    "value", ["", "Papaia", "papaia-lifecycle,", "a b", "x" * 64, ",".join(["a"] * 9)]
)
def test_lifecycle_callers_are_service_names(value: str) -> None:
    with pytest.raises(ConfigError, match="DATA_LIFECYCLE_CALLERS"):
        Settings.from_env(_env(**JOURNAL, DATA_LIFECYCLE_CALLERS=value))
