from __future__ import annotations

import base64
import binascii
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker


_SCHEMA_PATH = Path(__file__).with_name("trusted-keys-v1.schema.json")
with _SCHEMA_PATH.open("r", encoding="utf-8") as _schema_file:
    TRUSTED_KEYS_V1_SCHEMA = json.load(_schema_file)

Draft202012Validator.check_schema(TRUSTED_KEYS_V1_SCHEMA)
_VALIDATOR = Draft202012Validator(
    TRUSTED_KEYS_V1_SCHEMA,
    format_checker=FormatChecker(),
)


class TrustConfigurationError(ValueError):
    """Raised when external trust configuration is invalid or untrusted."""


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise TrustConfigurationError(f"Duplicate JSON object key: {key}")
        result[key] = value
    return result


def _reject_constant(value: str) -> None:
    raise TrustConfigurationError(f"Invalid JSON numeric constant: {value}")


def parse_trusted_keys_json(raw: bytes | str) -> dict[str, Any]:
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="strict")
        if not isinstance(raw, str):
            raise TypeError("Trust configuration must be UTF-8 bytes or text")
        config = json.loads(
            raw,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except TrustConfigurationError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as exc:
        raise TrustConfigurationError(f"Trust configuration JSON cannot be parsed: {exc}") from exc
    validate_trusted_keys(config)
    return config


def validate_trusted_keys(
    config: dict[str, Any],
    *,
    now: datetime | None = None,
) -> None:
    if not isinstance(config, dict):
        raise TrustConfigurationError("Trust configuration root must be a JSON object")

    errors = sorted(
        _VALIDATOR.iter_errors(config),
        key=lambda error: (list(map(str, error.absolute_path)), error.message),
    )
    if errors:
        first = errors[0]
        location = ".".join(str(part) for part in first.absolute_path) or "$"
        raise TrustConfigurationError(f"{location}: {first.message}")

    seen: set[str] = set()
    for entry in config["keys"]:
        key_id = entry["key_id"]
        if key_id in seen:
            raise TrustConfigurationError(f"Duplicate key_id: {key_id}")
        seen.add(key_id)

        try:
            raw_key = base64.b64decode(entry["public_key"], validate=True)
        except (binascii.Error, ValueError) as exc:
            raise TrustConfigurationError(f"Invalid base64 public key: {key_id}") from exc
        if len(raw_key) != 32:
            raise TrustConfigurationError(f"Ed25519 public key must be exactly 32 bytes: {key_id}")

        valid_from = _parse_utc(entry["valid_from"], "valid_from", key_id)
        valid_until_text = entry["valid_until"]
        valid_until = (
            _parse_utc(valid_until_text, "valid_until", key_id)
            if valid_until_text is not None
            else None
        )
        if valid_until is not None and valid_until <= valid_from:
            raise TrustConfigurationError(f"valid_until must be later than valid_from: {key_id}")

    # Time eligibility is checked for the selected key during verification.
    if now is not None and (now.tzinfo is None or now.utcoffset() is None):
        raise TrustConfigurationError("Current time must be timezone-aware")


def get_active_trusted_key(
    config: dict[str, Any],
    key_id: str,
    *,
    now: datetime | None = None,
) -> bytes:
    validate_trusted_keys(config)
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None or current.utcoffset() is None:
        raise TrustConfigurationError("Current time must be timezone-aware")
    current = current.astimezone(timezone.utc)

    matches = [entry for entry in config["keys"] if entry["key_id"] == key_id]
    if not matches:
        raise TrustConfigurationError(f"Signing key is not trusted: {key_id}")
    entry = matches[0]
    if entry["status"] != "active":
        raise TrustConfigurationError(f"Signing key is revoked: {key_id}")

    valid_from = _parse_utc(entry["valid_from"], "valid_from", key_id)
    valid_until = (
        _parse_utc(entry["valid_until"], "valid_until", key_id)
        if entry["valid_until"] is not None
        else None
    )
    if current < valid_from:
        raise TrustConfigurationError(f"Signing key is not yet valid: {key_id}")
    if valid_until is not None and current >= valid_until:
        raise TrustConfigurationError(f"Signing key has expired: {key_id}")

    return base64.b64decode(entry["public_key"], validate=True)


def _parse_utc(value: str, field: str, key_id: str) -> datetime:
    if not value.endswith("Z"):
        raise TrustConfigurationError(f"{field} must use UTC Z notation: {key_id}")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise TrustConfigurationError(f"Invalid {field}: {key_id}") from exc
    if parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        raise TrustConfigurationError(f"{field} must be UTC: {key_id}")
    return parsed.astimezone(timezone.utc)
