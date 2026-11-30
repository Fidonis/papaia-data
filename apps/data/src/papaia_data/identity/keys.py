"""Key pairs of Data's clients (`private_key_jwt`, RFC 7523).

One pair each for the sign-in client `papaia-data-ui` and the chain holder
`papaia-data`. A private key (EC P-256, ES256) lives in the module's key volume, readable by
the service user only. It is created on the first start and never leaves the
service. The public key set is written to the add-on's configuration folder,
from where the core's realm sync registers it at the client (manifest
`client_keys`). No admin token of the identity service is needed for that.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Final

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

ALGORITHM: Final = "ES256"
_COORDINATE = 32
_MAX_KEY_FILE = 16 * 1024
_FOREIGN_ACCESS = stat.S_IRWXG | stat.S_IRWXO


class KeyFileError(RuntimeError):
    """The key file cannot be used; the message names the file, never its content."""


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class Es256Signer:
    """Signs client assertions with the private key; the key never leaves this object."""

    __slots__ = ("_key", "_kid", "_public")

    def __init__(self, key: ec.EllipticCurvePrivateKey) -> None:
        if not isinstance(key.curve, ec.SECP256R1):
            raise KeyFileError("a client key must be on curve P-256")
        self._key = key
        numbers = key.public_key().public_numbers()
        self._public = {
            "kty": "EC",
            "crv": "P-256",
            "x": _b64url(numbers.x.to_bytes(_COORDINATE, "big")),
            "y": _b64url(numbers.y.to_bytes(_COORDINATE, "big")),
        }
        # RFC 7638 thumbprint: members in lexicographic order, no whitespace.
        canonical = json.dumps(self._public, sort_keys=True, separators=(",", ":"))
        self._kid = _b64url(hashlib.sha256(canonical.encode()).digest())

    def __repr__(self) -> str:
        return f"Es256Signer(kid={self._kid!r})"

    @property
    def alg(self) -> str:
        return ALGORITHM

    @property
    def kid(self) -> str:
        return self._kid

    def sign(self, signing_input: bytes) -> bytes:
        der = self._key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der)
        # JWS (RFC 7518 3.4) wants R || S, each 32 bytes, not DER.
        return r.to_bytes(_COORDINATE, "big") + s.to_bytes(_COORDINATE, "big")

    def public_jwks(self) -> dict[str, list[dict[str, str]]]:
        """The public key set the realm sync registers; no private member."""
        return {"keys": [{**self._public, "kid": self._kid, "use": "sig", "alg": ALGORITHM}]}


def load_or_create(path: Path) -> Es256Signer:
    """The signer of the key at `path`; a missing key is created (mode 0600).

    A key file that is a symbolic link, not a regular file or accessible by
    group or others is refused, as is anything but an unencrypted PKCS#8 EC
    P-256 private key.
    """
    if not path.parent.is_dir():
        raise KeyFileError(f"{path}: the key folder does not exist")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return _create(path)
    if not stat.S_ISREG(info.st_mode):
        raise KeyFileError(f"{path}: not a regular file")
    if info.st_mode & _FOREIGN_ACCESS:
        raise KeyFileError(f"{path}: readable or writable by group or others")
    if info.st_size > _MAX_KEY_FILE:
        raise KeyFileError(f"{path}: too large for a key file")
    try:
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
    except (ValueError, TypeError):
        raise KeyFileError(f"{path}: not an unencrypted PEM private key") from None
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise KeyFileError(f"{path}: not an EC private key")
    return Es256Signer(key)


def _create(path: Path) -> Es256Signer:
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    # O_EXCL: a key that appeared meanwhile is never overwritten.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(pem)
    return Es256Signer(key)


def publish_jwks(signer: Es256Signer, path: Path) -> bool:
    """Write the public key set to `path` (mode 0644) unless it is current.

    Returns True when the file was written. The file is replaced atomically, so
    the realm sync never reads half a file.
    """
    document = json.dumps(signer.public_jwks(), indent=2, sort_keys=True) + "\n"
    if not path.parent.is_dir():
        raise KeyFileError(f"{path}: the folder for the public key set does not exist")
    if path.is_symlink():
        raise KeyFileError(f"{path}: is a symbolic link")
    with contextlib.suppress(FileNotFoundError):
        if path.read_text(encoding="utf-8") == document:
            return False
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.unlink(missing_ok=True)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(document)
    os.chmod(temporary, 0o644)  # the umask must not narrow what the core reads
    temporary.replace(path)
    return True
