from __future__ import annotations

from dataclasses import dataclass
from os import PathLike
from typing import Any

from .artifact_reader import ArtifactReader, VerifiedArtifact
from .canonical import canonical_hash, canonical_json
from .fingerprints import compute_definition_hash
from .validation import validate_manifest


class BuildManifestError(ValueError):
    """Raised when build inputs cannot produce a valid Manifest v1."""


@dataclass(frozen=True)
class BuildResult:
    manifest: dict[str, Any]
    manifest_bytes: bytes
    artifact_contents: dict[str, bytes]


class ArtifactCollector:
    """Collect only explicitly declared files beneath a secure release root."""

    _RESERVED = {"manifest.json", "manifest.sig"}

    def __init__(self, release_root: str | PathLike[str]):
        self.release_root = release_root

    def collect(self, artifact_specs: list[dict[str, Any]]) -> dict[str, VerifiedArtifact]:
        if not isinstance(artifact_specs, list):
            raise BuildManifestError("artifacts must be an explicit list")
        ids: set[str] = set()
        paths: set[str] = set()
        collected: dict[str, VerifiedArtifact] = {}
        try:
            with ArtifactReader(self.release_root) as reader:
                for spec in artifact_specs:
                    if not isinstance(spec, dict):
                        raise BuildManifestError("Each artifact declaration must be an object")
                    artifact_id, path = spec.get("artifact_id"), spec.get("path")
                    if not isinstance(artifact_id, str) or not artifact_id:
                        raise BuildManifestError("Every artifact requires artifact_id")
                    if not isinstance(path, str) or not path:
                        raise BuildManifestError("Every artifact requires path")
                    if artifact_id in ids or path in paths:
                        raise BuildManifestError("Artifact IDs and paths must be unique")
                    if path in self._RESERVED:
                        raise BuildManifestError("Manifest and signature files cannot be collected as artifacts")
                    ids.add(artifact_id)
                    paths.add(path)
                    collected[artifact_id] = reader.read_raw(artifact_id, path)
        except (OSError, ValueError) as exc:
            if isinstance(exc, BuildManifestError):
                raise
            raise BuildManifestError(str(exc)) from exc
        return collected


class ManifestBuilder:
    """Build and validate Manifest v1 in memory; signing remains a separate step."""

    def build(self, spec: dict[str, Any], collected: dict[str, VerifiedArtifact]) -> BuildResult:
        if not isinstance(spec, dict) or not isinstance(collected, dict):
            raise BuildManifestError("Build specification and collected artifacts must be objects")
        if not all(isinstance(item, VerifiedArtifact) for item in collected.values()):
            raise BuildManifestError("Collected artifacts must come from ArtifactCollector")
        if any(key != item.artifact_id for key, item in collected.items()):
            raise BuildManifestError("Collected artifact keys must match artifact IDs")
        if len({item.path for item in collected.values()}) != len(collected):
            raise BuildManifestError("Collected artifact paths must be unique")

        artifact_records = [
            {"artifact_id": item.artifact_id, "path": item.path, "sha256": item.sha256}
            for item in sorted(collected.values(), key=lambda item: item.artifact_id)
        ]
        known_artifacts = set(collected)
        components = []
        component_specs = spec.get("shared_components", [])
        tool_specs = spec.get("tools", [])
        dependency_specs = spec.get("dependencies", [])
        environment_specs = spec.get("environments")
        if not all(isinstance(items, list) for items in (component_specs, tool_specs, dependency_specs, environment_specs)):
            raise BuildManifestError("components, tools, dependencies, and environments must be lists")

        artifact_by_id = {record["artifact_id"]: record for record in artifact_records}
        for item in component_specs:
            if not isinstance(item, dict):
                raise BuildManifestError("Each shared component must be an object")
            ids = item.get("artifact_ids")
            self._require_ids(ids, known_artifacts, "shared component artifact_ids")
            components.append({
                "component_id": item["component_id"],
                "version": item["version"],
                "fingerprint": canonical_hash({
                    "fingerprint_version": 1,
                    "component_id": item["component_id"],
                    "version": item["version"],
                    "artifacts": [artifact_by_id[key] for key in sorted(ids)],
                }),
            })

        tools = []
        for item in tool_specs:
            if not isinstance(item, dict):
                raise BuildManifestError("Each tool must be an object")
            definition = item.get("definition")
            if not isinstance(definition, dict):
                raise BuildManifestError("Each tool requires a complete definition object")
            if definition.get("name") != item.get("name") or definition.get("version") != item.get("version"):
                raise BuildManifestError("Tool identity/version must match its hashed definition")
            implementation_ids = item.get("artifact_ids")
            self._require_ids(implementation_ids, known_artifacts, "tool artifact_ids")
            try:
                definition_hash = compute_definition_hash(**definition)
            except (TypeError, ValueError) as exc:
                raise BuildManifestError(f"Invalid definition for tool {item.get('name')!r}: {exc}") from exc
            tools.append({
                "name": item["name"],
                "version": item["version"],
                "definition_hash": definition_hash,
                "implementation_hash": canonical_hash({
                    "implementation_version": 1,
                    "artifacts": [artifact_by_id[key] for key in sorted(implementation_ids)],
                }),
                "artifact_ids": sorted(implementation_ids),
            })

        dependencies = []
        for item in dependency_specs:
            if not isinstance(item, dict):
                raise BuildManifestError("Each dependency node must be an object")
            dependencies.append({
                "tool_name": item["tool_name"],
                "artifact_ids": sorted(item["artifact_ids"]),
                "shared_component_ids": sorted(item["shared_component_ids"]),
                "environment_ids": sorted(item["environment_ids"]),
            })

        manifest = {
            "manifest_version": 1,
            "build_id": spec["build_id"],
            "source_commit": spec["source_commit"],
            "created_at": spec["created_at"],
            "signing": {"algorithm": "Ed25519", "key_id": spec["key_id"]},
            "artifacts": artifact_records,
            "shared_components": sorted(components, key=lambda item: item["component_id"]),
            "tools": sorted(tools, key=lambda item: item["name"]),
            "environments": sorted(environment_specs, key=lambda item: item["environment_id"]),
            "dependencies": sorted(dependencies, key=lambda item: item["tool_name"]),
        }
        try:
            validate_manifest(manifest)
            encoded = canonical_json(manifest)
        except (TypeError, ValueError, KeyError) as exc:
            raise BuildManifestError(f"Build inputs do not produce a valid Manifest: {exc}") from exc
        return BuildResult(
            manifest=manifest,
            manifest_bytes=encoded,
            artifact_contents={key: value.content for key, value in collected.items()},
        )

    @staticmethod
    def _require_ids(values: Any, known: set[str], label: str) -> None:
        if (
            not isinstance(values, list)
            or any(not isinstance(value, str) or not value for value in values)
            or len(values) != len(set(values))
        ):
            raise BuildManifestError(f"{label} must be a unique list of non-empty strings")
        missing = set(values) - known
        if missing:
            raise BuildManifestError(f"{label} references uncollected artifacts: {sorted(missing)}")
