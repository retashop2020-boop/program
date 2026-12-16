from __future__ import annotations

import hashlib
from typing import Any

from .canonical import canonical_hash
from .validation import validate_manifest
from .validation_v2 import validate_manifest_v2


class FingerprintError(ValueError):
    """Raised when a tool or dependency fingerprint cannot be computed."""


def artifact_hash_bytes(content: bytes) -> str:
    """Hash the exact raw bytes of an artifact."""
    if not isinstance(content, bytes):
        raise TypeError("Artifact content must be bytes")
    return hashlib.sha256(content).hexdigest()


def verify_artifact_bytes(artifact: dict[str, Any], content: bytes) -> None:
    """Verify supplied artifact bytes against one Manifest artifact record."""
    if not isinstance(artifact, dict) or not isinstance(artifact.get("sha256"), str):
        raise FingerprintError("Artifact record must contain a SHA-256 digest")
    actual = artifact_hash_bytes(content)
    if actual != artifact["sha256"]:
        raise FingerprintError("Artifact content hash does not match Manifest")


def compute_definition_hash(
    *,
    name: str,
    version: str,
    input_schema: dict[str, Any],
    description: str,
    behavior_contract: str,
    mutability: str,
    access_policy: dict[str, Any],
) -> str:
    """Hash the complete security-relevant public contract of a tool."""
    if not isinstance(name, str) or not name:
        raise FingerprintError("Tool name must be a non-empty string")
    if not isinstance(version, str) or not version:
        raise FingerprintError("Tool version must be a non-empty string")
    if not isinstance(input_schema, dict):
        raise FingerprintError("Tool input_schema must be an object")
    if not isinstance(description, str) or not description:
        raise FingerprintError("Tool description must be a non-empty string")
    if not isinstance(behavior_contract, str) or not behavior_contract:
        raise FingerprintError("Tool behavior_contract must be a non-empty string")
    if mutability not in {"read_only", "mutating"}:
        raise FingerprintError("Tool mutability must be read_only or mutating")
    if not isinstance(access_policy, dict):
        raise FingerprintError("Tool access_policy must be an object")

    payload = {
        "definition_version": 1,
        "name": name,
        "version": version,
        "input_schema": input_schema,
        "description": description,
        "behavior_contract": behavior_contract,
        "mutability": mutability,
        "access_policy": access_policy,
    }
    try:
        return canonical_hash(payload)
    except (TypeError, ValueError) as exc:
        raise FingerprintError(f"Tool definition cannot be canonicalized: {exc}") from exc


def _index_manifest(manifest: dict[str, Any]) -> dict[str, dict[str, dict[str, Any]]]:
    if manifest.get("manifest_version") == 2:
        validate_manifest_v2(manifest)
    else:
        validate_manifest(manifest)
    return {
        "tools": {item["name"]: item for item in manifest["tools"]},
        "artifacts": {item["artifact_id"]: item for item in manifest["artifacts"]},
        "components": {
            item["component_id"]: item for item in manifest["shared_components"]
        },
        "environments": {
            item["environment_id"]: item for item in manifest["environments"]
        },
        "dependencies": {
            item["tool_name"]: item for item in manifest["dependencies"]
        },
    }


def _get_tool_data(manifest: dict[str, Any], tool_name: str):
    indexes = _index_manifest(manifest)
    tool = indexes["tools"].get(tool_name)
    dependency = indexes["dependencies"].get(tool_name)
    if tool is None or dependency is None:
        raise FingerprintError(f"Unknown tool in Manifest dependency graph: {tool_name}")
    return indexes, tool, dependency


def compute_tool_fingerprint(manifest: dict[str, Any], tool_name: str) -> str:
    """Fingerprint a tool and its explicitly assigned implementation artifacts."""
    indexes, tool, dependency = _get_tool_data(manifest, tool_name)
    artifact_ids = sorted(dependency["artifact_ids"])
    artifacts = [indexes["artifacts"][item] for item in artifact_ids]
    payload = {
        "fingerprint_version": 1,
        "tool": {
            "name": tool["name"],
            "version": tool["version"],
            "definition_hash": tool["definition_hash"],
            "implementation_hash": tool["implementation_hash"],
        },
        "artifacts": artifacts,
    }
    return canonical_hash(payload)


def compute_shared_runtime_fingerprint(manifest: dict[str, Any], tool_name: str) -> str:
    """Fingerprint only shared components and environments declared for this tool."""
    indexes, _tool, dependency = _get_tool_data(manifest, tool_name)
    component_ids = sorted(dependency["shared_component_ids"])
    environment_ids = sorted(dependency["environment_ids"])
    runtime = manifest.get("python_runtime", {})
    external_by_id = {
        item["dependency_id"]: item
        for item in runtime.get("external_dependencies", [])
    }
    external_ids = sorted(
        set(runtime.get("runtime_dependency_ids", []))
        | set(dependency.get("external_dependency_ids", []))
    )
    payload = {
        "fingerprint_version": 1,
        "shared_components": [indexes["components"][item] for item in component_ids],
        "environments": [indexes["environments"][item] for item in environment_ids],
        "external_dependencies": [external_by_id[item] for item in external_ids],
    }
    return canonical_hash(payload)


def compute_execution_fingerprint(
    manifest: dict[str, Any],
    tool_name: str,
    arguments: dict[str, Any],
) -> str:
    """Bind the tool, exact JSON arguments, and its declared runtime dependencies."""
    if not isinstance(arguments, dict):
        raise FingerprintError("Tool arguments must be a JSON object")
    payload = {
        "fingerprint_version": 1,
        "manifest_version": manifest.get("manifest_version"),
        "tool_fingerprint": compute_tool_fingerprint(manifest, tool_name),
        "arguments_hash": canonical_hash(arguments),
        "shared_runtime_fingerprint": compute_shared_runtime_fingerprint(
            manifest, tool_name
        ),
    }
    return canonical_hash(payload)
