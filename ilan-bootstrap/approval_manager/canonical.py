from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def _validate_json_value(value: Any, path: str = "$") -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite number at {path}")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _validate_json_value(item, f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"JSON object key at {path} must be a string")
            _validate_json_value(item, f"{path}.{key}")
        return
    raise TypeError(f"Unsupported JSON value at {path}: {type(value).__name__}")


def canonical_json(arguments: dict[str, Any]) -> str:
    """Return the v1 canonical JSON representation for tool arguments."""
    if not isinstance(arguments, dict):
        raise TypeError("Tool arguments must be a JSON object")
    _validate_json_value(arguments)
    return json.dumps(
        arguments,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def canonical_hash(arguments: dict[str, Any]) -> str:
    payload = canonical_json(arguments).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def canonical_payload(arguments: dict[str, Any]) -> tuple[str, str]:
    payload = canonical_json(arguments)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return payload, digest
