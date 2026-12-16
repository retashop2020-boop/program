from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from .artifact_reader import VerifiedArtifact
from .canonical import canonical_hash, canonical_json
from .fingerprints import compute_definition_hash
from .validation_v2 import validate_manifest_and_inventory_v2


class BuildManifestV2Error(ValueError):
    """Raised when explicit inputs cannot produce a valid Manifest v2."""


@dataclass(frozen=True)
class BuildResultV2:
    manifest: dict[str, Any]
    manifest_bytes: bytes
    inventory: dict[str, Any]
    inventory_bytes: bytes
    artifact_contents: dict[str, bytes]


class ManifestV2Builder:
    """Build Manifest v2 and its signed-runtime Inventory from explicit inputs.

    The caller supplies already-collected immutable artifact bytes and an Inventory
    produced from the target environment. No live environment is modified here.
    """

    def build(
        self,
        spec: dict[str, Any],
        collected: dict[str, VerifiedArtifact],
        inventory: dict[str, Any],
    ) -> BuildResultV2:
        if not isinstance(spec, dict) or not isinstance(collected, dict) or not isinstance(inventory, dict):
            raise BuildManifestV2Error("spec, collected artifacts, and inventory must be objects")
        if not all(isinstance(item, VerifiedArtifact) for item in collected.values()):
            raise BuildManifestV2Error("Collected artifacts must come from ArtifactCollector")
        if any(key != item.artifact_id for key, item in collected.items()):
            raise BuildManifestV2Error("Collected artifact keys must match artifact IDs")
        if len({item.path for item in collected.values()}) != len(collected):
            raise BuildManifestV2Error("Collected artifact paths must be unique")

        runtime_spec = spec.get("python_runtime")
        if not isinstance(runtime_spec, dict):
            raise BuildManifestV2Error("python_runtime must be an explicit object")
        inventory_id = runtime_spec.get("inventory_artifact_id")
        inventory_path = spec.get("inventory_path")
        if not isinstance(inventory_id, str) or not inventory_id:
            raise BuildManifestV2Error("python_runtime.inventory_artifact_id is required")
        if not isinstance(inventory_path, str) or not inventory_path:
            raise BuildManifestV2Error("inventory_path is required")
        if inventory_id in collected:
            raise BuildManifestV2Error("Inventory artifact ID is reserved for generated Inventory")
        if inventory_path in {item.path for item in collected.values()}:
            raise BuildManifestV2Error("Inventory path collides with a collected artifact")
        if inventory_path in {"manifest.json", "manifest.sig"}:
            raise BuildManifestV2Error("Inventory path collides with a reserved Release file")

        inventory_snapshot = {
            "inventory_version": inventory.get("inventory_version"),
            "environment_id": inventory.get("environment_id"),
            "files": sorted(
                [dict(item) for item in inventory.get("files", [])],
                key=lambda item: item.get("path", ""),
            ),
            "scan_roots": sorted(inventory.get("scan_roots", [])),
        }
        try:
            inventory_bytes = canonical_json(inventory_snapshot)
        except (TypeError, ValueError) as exc:
            raise BuildManifestV2Error(f"Inventory cannot be canonicalized: {exc}") from exc

        artifact_records = [
            {"artifact_id": item.artifact_id, "path": item.path, "sha256": item.sha256}
            for item in sorted(collected.values(), key=lambda item: item.artifact_id)
        ]
        artifact_records.append({
            "artifact_id": inventory_id,
            "path": inventory_path,
            "sha256": hashlib.sha256(inventory_bytes).hexdigest(),
        })
        artifact_by_id = {item["artifact_id"]: item for item in artifact_records}
        if len(artifact_by_id) != len(artifact_records):
            raise BuildManifestV2Error("Artifact IDs must be unique")
        if len({item["path"] for item in artifact_records}) != len(artifact_records):
            raise BuildManifestV2Error("Artifact paths must be unique")

        components = []
        component_specs = spec.get("shared_components", [])
        for item in component_specs:
            ids = item.get("artifact_ids")
            self._require_ids(ids, set(artifact_by_id), "shared component artifact_ids")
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
        for item in spec.get("tools", []):
            definition = item.get("definition")
            if not isinstance(definition, dict):
                raise BuildManifestV2Error("Every Tool requires a complete definition")
            if definition.get("name") != item.get("name") or definition.get("version") != item.get("version"):
                raise BuildManifestV2Error("Tool identity/version must match its definition")
            ids = item.get("artifact_ids")
            self._require_ids(ids, set(artifact_by_id), "tool artifact_ids")
            try:
                definition_hash = compute_definition_hash(**definition)
            except (TypeError, ValueError) as exc:
                raise BuildManifestV2Error(f"Invalid Tool definition {item.get('name')!r}: {exc}") from exc
            tools.append({
                "name": item["name"],
                "version": item["version"],
                "definition_hash": definition_hash,
                "implementation_hash": canonical_hash({
                    "implementation_version": 2,
                    "artifacts": [artifact_by_id[key] for key in sorted(ids)],
                }),
                "artifact_ids": sorted(ids),
            })

        dependencies = []
        for item in spec.get("dependencies", []):
            dependencies.append({
                "tool_name": item["tool_name"],
                "artifact_ids": sorted(item["artifact_ids"]),
                "shared_component_ids": sorted(item["shared_component_ids"]),
                "environment_ids": sorted(item["environment_ids"]),
                "external_dependency_ids": sorted(item["external_dependency_ids"]),
            })

        external_dependencies = []
        for item in runtime_spec.get("external_dependencies", []):
            wheel_id = item.get("wheel_artifact_id")
            wheel = artifact_by_id.get(wheel_id)
            if wheel is None:
                raise BuildManifestV2Error(f"Unknown Wheel Artifact: {wheel_id!r}")
            if not wheel["path"].lower().endswith(".whl"):
                raise BuildManifestV2Error(f"Wheel artifact must end with .whl: {wheel['path']}")
            external_dependencies.append({
                "dependency_id": item["dependency_id"],
                "distribution_name": item["distribution_name"],
                "version": item["version"],
                "wheel_artifact_id": wheel_id,
                "wheel_sha256": wheel["sha256"],
                "import_names": sorted(item["import_names"]),
            })

        runtime_dependency_ids = runtime_spec.get("runtime_dependency_ids", [])
        self._require_ids(
            runtime_dependency_ids,
            {item["dependency_id"] for item in external_dependencies},
            "python_runtime.runtime_dependency_ids",
        )
        runtime = {
            "runtime_id": runtime_spec["runtime_id"],
            "environment_id": runtime_spec["environment_id"],
            "identity": dict(runtime_spec["identity"]),
            "stdlib_allowlist": sorted(runtime_spec["stdlib_allowlist"]),
            "modules": sorted(
                [dict(item) for item in runtime_spec["modules"]],
                key=lambda item: item["module_name"],
            ),
            "resources": sorted(
                [dict(item) for item in runtime_spec["resources"]],
                key=lambda item: (item["package_name"], item["relative_path"]),
            ),
            "external_dependencies": sorted(
                external_dependencies, key=lambda item: item["dependency_id"]
            ),
            "runtime_dependency_ids": sorted(runtime_dependency_ids),
            "inventory_artifact_id": inventory_id,
        }
        manifest = {
            "manifest_version": 2,
            "build_id": spec["build_id"],
            "source_commit": spec["source_commit"],
            "created_at": spec["created_at"],
            "signing": {"algorithm": "Ed25519", "key_id": spec["key_id"]},
            "artifacts": artifact_records,
            "shared_components": sorted(components, key=lambda item: item["component_id"]),
            "tools": sorted(tools, key=lambda item: item["name"]),
            "environments": sorted(
                [dict(item) for item in spec["environments"]],
                key=lambda item: item["environment_id"],
            ),
            "dependencies": sorted(dependencies, key=lambda item: item["tool_name"]),
            "python_runtime": runtime,
        }
        try:
            validate_manifest_and_inventory_v2(manifest, inventory_snapshot)
            encoded = canonical_json(manifest)
        except (TypeError, ValueError, KeyError) as exc:
            raise BuildManifestV2Error(
                f"Build inputs do not produce a valid Manifest v2 and Inventory: {exc}"
            ) from exc

        contents = {key: value.content for key, value in collected.items()}
        contents[inventory_id] = inventory_bytes
        return BuildResultV2(
            manifest=manifest,
            manifest_bytes=encoded,
            inventory=inventory_snapshot,
            inventory_bytes=inventory_bytes,
            artifact_contents=contents,
        )

    @staticmethod
    def _require_ids(values: Any, known: set[str], label: str) -> None:
        if (
            not isinstance(values, list)
            or any(not isinstance(value, str) or not value for value in values)
            or len(values) != len(set(values))
        ):
            raise BuildManifestV2Error(f"{label} must be a unique list of non-empty strings")
        missing = set(values) - known
        if missing:
            raise BuildManifestV2Error(f"{label} references uncollected artifacts: {sorted(missing)}")
