from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

from .canonical import canonical_json


_SCHEMA_PATH = Path(__file__).with_name("manifest-v1.schema.json")
with _SCHEMA_PATH.open("r", encoding="utf-8") as _schema_file:
    MANIFEST_V1_SCHEMA = json.load(_schema_file)

Draft202012Validator.check_schema(MANIFEST_V1_SCHEMA)
_VALIDATOR = Draft202012Validator(
    MANIFEST_V1_SCHEMA,
    format_checker=FormatChecker(),
)


class ManifestValidationError(ValueError):
    """Raised when a Manifest v1 document is invalid."""


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ManifestValidationError(f"Duplicate JSON object key: {key}")
        result[key] = value
    return result


def _reject_non_json_constant(value: str) -> None:
    raise ManifestValidationError(f"Invalid JSON numeric constant: {value}")


def parse_manifest_json(raw: bytes | str) -> dict[str, Any]:
    """Parse UTF-8 JSON while rejecting duplicate keys and non-JSON constants."""
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", errors="strict")
        if not isinstance(raw, str):
            raise TypeError("Manifest input must be UTF-8 bytes or text")
        value = json.loads(
            raw,
            object_pairs_hook=_reject_duplicate_keys,
            parse_constant=_reject_non_json_constant,
        )
    except ManifestValidationError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError) as exc:
        raise ManifestValidationError(f"Manifest JSON cannot be parsed: {exc}") from exc
    if not isinstance(value, dict):
        raise ManifestValidationError("Manifest root must be a JSON object")
    validate_manifest(value)
    return value


def validate_manifest(manifest: dict[str, Any]) -> None:
    """Validate Manifest v1 schema and cross-reference/path invariants."""
    if not isinstance(manifest, dict):
        raise ManifestValidationError("Manifest root must be a JSON object")
    try:
        canonical_json(manifest)
    except (TypeError, ValueError) as exc:
        raise ManifestValidationError(f"Manifest is not RFC 8785 canonicalizable: {exc}") from exc

    errors = sorted(
        _VALIDATOR.iter_errors(manifest),
        key=lambda error: (list(map(str, error.absolute_path)), error.message),
    )
    if errors:
        first = errors[0]
        location = ".".join(str(part) for part in first.absolute_path) or "$"
        raise ManifestValidationError(f"{location}: {first.message}")

    artifact_ids = [item["artifact_id"] for item in manifest["artifacts"]]
    component_ids = [item["component_id"] for item in manifest["shared_components"]]
    environment_ids = [item["environment_id"] for item in manifest["environments"]]
    tool_names = [item["name"] for item in manifest["tools"]]

    _require_unique("artifact_id", artifact_ids)
    artifact_paths = [item["path"] for item in manifest["artifacts"]]
    _require_unique("artifact path", artifact_paths)
    if any(path in {"manifest.json", "manifest.sig"} for path in artifact_paths):
        raise ManifestValidationError("Artifact path conflicts with reserved Release control file")
    for path in artifact_paths:
        if any(other.startswith(path + "/") for other in artifact_paths):
            raise ManifestValidationError(f"Artifact path conflicts with a directory prefix: {path}")
    _require_unique("component_id", component_ids)
    _require_unique("environment_id", environment_ids)
    _require_unique("tool name", tool_names)

    artifact_set = set(artifact_ids)
    component_set = set(component_ids)
    environment_set = set(environment_ids)
    tool_set = set(tool_names)

    for artifact in manifest["artifacts"]:
        _validate_artifact_path(artifact["path"])

    for tool in manifest["tools"]:
        _require_references("tool artifact_ids", tool["artifact_ids"], artifact_set)

    dependency_names: list[str] = []
    for dependency in manifest["dependencies"]:
        name = dependency["tool_name"]
        dependency_names.append(name)
        if name not in tool_set:
            raise ManifestValidationError(f"Dependency references unknown tool: {name}")
        _require_references("dependency artifact_ids", dependency["artifact_ids"], artifact_set)
        _require_references(
            "dependency shared_component_ids",
            dependency["shared_component_ids"],
            component_set,
        )
        _require_references(
            "dependency environment_ids",
            dependency["environment_ids"],
            environment_set,
        )
    _require_unique("dependency tool_name", dependency_names)
    if set(dependency_names) != tool_set:
        missing = sorted(tool_set - set(dependency_names))
        extra = sorted(set(dependency_names) - tool_set)
        raise ManifestValidationError(
            f"Dependency graph must define each tool exactly once; missing={missing}, extra={extra}"
        )

    dependency_by_tool = {item["tool_name"]: item for item in manifest["dependencies"]}
    for tool in manifest["tools"]:
        declared = set(tool["artifact_ids"])
        graph_declared = set(dependency_by_tool[tool["name"]]["artifact_ids"])
        if declared != graph_declared:
            raise ManifestValidationError(
                f"Tool artifact references disagree with dependency graph: {tool['name']}"
            )


def _require_unique(label: str, values: list[str]) -> None:
    if len(values) != len(set(values)):
        raise ManifestValidationError(f"Duplicate {label}")


def _require_references(label: str, references: list[str], known: set[str]) -> None:
    missing = sorted(set(references) - known)
    if missing:
        raise ManifestValidationError(f"{label} references unknown IDs: {missing}")


def _validate_artifact_path(value: str) -> None:
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or not path.parts
        or any(part in {"", ".", ".."} for part in path.parts)
        or "\\" in value
        or ":" in path.parts[0]
        or value.startswith("//")
    ):
        raise ManifestValidationError(f"Artifact path is not normalized and relative: {value}")
    if str(path) != value:
        raise ManifestValidationError(f"Artifact path is not normalized: {value}")

    canonical_json({"path": value})
