from __future__ import annotations

import base64
import binascii
from datetime import datetime

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .canonical import canonical_json
from .trust import TrustConfigurationError, get_active_trusted_key
from .validation import parse_manifest_json


class ManifestSignatureError(ValueError):
    """Raised when a detached Manifest signature is invalid."""


def _validated_manifest_payload(manifest: dict) -> tuple[bytes, dict]:
    """Freeze caller data into one canonical byte snapshot and validate that snapshot."""
    try:
        payload = canonical_json(manifest)
        snapshot = parse_manifest_json(payload)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Manifest cannot be canonicalized and validated: {exc}") from exc
    return payload, snapshot


def sign_manifest(manifest: dict, private_key: Ed25519PrivateKey) -> str:
    """Sign the exact RFC 8785 bytes from one validated immutable snapshot."""
    if not isinstance(private_key, Ed25519PrivateKey):
        raise TypeError("private_key must be an Ed25519PrivateKey")
    payload, _snapshot = _validated_manifest_payload(manifest)
    signature = private_key.sign(payload)
    return base64.b64encode(signature).decode("ascii")


def verify_manifest_signature(
    manifest: dict,
    detached_signature: str | bytes,
    trusted_keys: dict,
    *,
    now: datetime | None = None,
) -> None:
    """Verify a detached Base64 Ed25519 signature against external trust data."""
    payload, snapshot = _validated_manifest_payload(manifest)
    if isinstance(detached_signature, bytes):
        try:
            detached_signature = detached_signature.decode("ascii")
        except UnicodeDecodeError as exc:
            raise ManifestSignatureError("Signature file must contain ASCII Base64") from exc
    if not isinstance(detached_signature, str):
        raise ManifestSignatureError("Signature must be Base64 text")

    try:
        signature = base64.b64decode(detached_signature, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ManifestSignatureError("Detached signature is not valid Base64") from exc
    if len(signature) != 64:
        raise ManifestSignatureError("Ed25519 detached signature must be exactly 64 bytes")

    key_id = snapshot["signing"]["key_id"]
    try:
        public_key_bytes = get_active_trusted_key(trusted_keys, key_id, now=now)
    except TrustConfigurationError:
        raise
    try:
        public_key = Ed25519PublicKey.from_public_bytes(public_key_bytes)
        public_key.verify(signature, payload)
    except InvalidSignature as exc:
        raise ManifestSignatureError("Detached Ed25519 signature verification failed") from exc
    except ValueError as exc:
        raise ManifestSignatureError("Invalid Ed25519 public key") from exc
