from __future__ import annotations

import hashlib
from typing import Any

import rfc8785


def canonical_json(value: Any) -> bytes:
    """Serialize a JSON value using RFC 8785 JSON Canonicalization Scheme.

    The returned bytes are the exact UTF-8 payload to sign or hash.
    RFC 8785 number-domain and string constraints are enforced by rfc8785.
    """
    if not isinstance(value, dict):
        raise TypeError("Canonical Manifest payload must be a JSON object")
    try:
        return rfc8785.dumps(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Value cannot be represented as RFC 8785 JCS: {exc}") from exc


def canonical_hash(value: Any) -> str:
    """Return the lowercase SHA-256 digest of RFC 8785 canonical bytes."""
    return hashlib.sha256(canonical_json(value)).hexdigest()
