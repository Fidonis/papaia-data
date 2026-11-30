"""Key pair of `papaia-data-ui` for `private_key_jwt` and its public key set."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from jwt.algorithms import ECAlgorithm
from papaia_kit.exchange import PrivateKeyJwt

from papaia_data.identity.keys import KeyFileError, load_or_create, publish_jwks

PRIVATE_MEMBERS = {"d", "p", "q", "dp", "dq", "qi", "oth", "k"}


def test_first_start_creates_a_key_readable_by_the_service_only(tmp_keys: Path) -> None:
    path = tmp_keys / "papaia-data-ui.pem"
    signer = load_or_create(path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert signer.alg == "ES256"
    # The same key on the next start.
    assert load_or_create(path).kid == signer.kid


def test_public_key_set_has_no_private_member(tmp_keys: Path) -> None:
    signer = load_or_create(tmp_keys / "k.pem")
    (key,) = signer.public_jwks()["keys"]
    assert not PRIVATE_MEMBERS & set(key)
    assert key == {**key, "kty": "EC", "crv": "P-256", "use": "sig", "alg": "ES256"}
    assert key["kid"] == signer.kid
    assert repr(signer) == f"Es256Signer(kid={signer.kid!r})"


def test_assertion_verifies_with_the_published_key(tmp_keys: Path) -> None:
    signer = load_or_create(tmp_keys / "k.pem")
    form: dict[str, str] = {}
    PrivateKeyJwt(signer).apply(
        "papaia-data-ui", "https://auth.example.invalid/token", 1_800_000_000, form, {}
    )
    (key,) = signer.public_jwks()["keys"]
    claims = jwt.decode(
        form["client_assertion"],
        ECAlgorithm.from_jwk(json.dumps(key)),
        algorithms=["ES256"],
        audience="https://auth.example.invalid/token",
        options={"verify_exp": False, "verify_iat": False},
    )
    assert claims["iss"] == claims["sub"] == "papaia-data-ui"
    assert jwt.get_unverified_header(form["client_assertion"])["kid"] == signer.kid


def test_key_readable_by_others_is_refused(tmp_keys: Path) -> None:
    path = tmp_keys / "k.pem"
    load_or_create(path)
    os.chmod(path, 0o640)
    with pytest.raises(KeyFileError, match="group or others"):
        load_or_create(path)


def test_symbolic_link_is_refused(tmp_keys: Path, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.pem"
    load_or_create(target)
    link = tmp_keys / "k.pem"
    link.symlink_to(target)
    with pytest.raises(KeyFileError, match="not a regular file"):
        load_or_create(link)


def _write(path: Path, data: bytes) -> None:
    path.write_bytes(data)
    os.chmod(path, 0o600)


def test_other_key_types_are_refused(tmp_keys: Path) -> None:
    path = tmp_keys / "k.pem"
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    _write(
        path,
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
    )
    with pytest.raises(KeyFileError, match="not an EC private key"):
        load_or_create(path)
    p384 = ec.generate_private_key(ec.SECP384R1())
    _write(
        path,
        p384.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
    )
    with pytest.raises(KeyFileError, match="P-256"):
        load_or_create(path)


def test_garbage_is_refused_without_echoing_it(tmp_keys: Path) -> None:
    path = tmp_keys / "k.pem"
    _write(path, b"not-a-key-but-secret-looking-text")
    with pytest.raises(KeyFileError) as refused:
        load_or_create(path)
    assert "secret-looking" not in str(refused.value)


def test_missing_key_folder_is_refused(tmp_path: Path) -> None:
    with pytest.raises(KeyFileError, match="key folder"):
        load_or_create(tmp_path / "absent" / "k.pem")


def test_public_key_set_is_written_once_and_world_readable(tmp_keys: Path, tmp_path: Path) -> None:
    signer = load_or_create(tmp_keys / "k.pem")
    target = tmp_path / "client-keys"
    target.mkdir()
    path = target / "papaia-data-ui.jwks.json"
    assert publish_jwks(signer, path) is True
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert json.loads(path.read_text()) == signer.public_jwks()
    assert publish_jwks(signer, path) is False
    other = load_or_create(tmp_keys / "other.pem")
    assert publish_jwks(other, path) is True
    assert json.loads(path.read_text()) == other.public_jwks()
    assert sorted(p.name for p in target.iterdir()) == ["papaia-data-ui.jwks.json"]


def test_public_key_set_is_not_written_through_a_link(tmp_keys: Path, tmp_path: Path) -> None:
    signer = load_or_create(tmp_keys / "k.pem")
    link = tmp_path / "jwks.json"
    link.symlink_to(tmp_path / "target.json")
    with pytest.raises(KeyFileError, match="symbolic link"):
        publish_jwks(signer, link)
    with pytest.raises(KeyFileError, match="folder"):
        publish_jwks(signer, tmp_path / "absent" / "jwks.json")
