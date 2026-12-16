import copy
import hashlib
import json

import pytest

from manifest_core.validation_v2 import (
    ManifestV2ValidationError,
    PythonRuntimeInventoryValidationError,
    parse_manifest_v2_json,
    parse_python_runtime_inventory_v1_json,
    validate_manifest_and_inventory_v2,
    validate_manifest_v2,
    validate_python_runtime_inventory_v1,
)
from manifest_core.manifest_dispatch import ManifestVersionError, validate_manifest_by_version


H = "a" * 64


def valid_pair():
    artifacts = [
        {"artifact_id": "tool-py", "path": "ilan_tool.py", "sha256": H},
        {"artifact_id": "wheel-jsonschema", "path": "wheels/jsonschema.whl", "sha256": "b" * 64},
        {"artifact_id": "inventory", "path": "inventory/python.json", "sha256": "c" * 64},
    ]
    manifest = {
        "manifest_version": 2,
        "build_id": "build-v2-test",
        "source_commit": "d" * 40,
        "created_at": "2026-12-16T10:00:00Z",
        "signing": {"algorithm": "Ed25519", "key_id": "test-key"},
        "artifacts": artifacts,
        "shared_components": [],
        "tools": [{
            "name": "read_file", "version": "1.0.0", "definition_hash": H,
            "implementation_hash": H, "artifact_ids": ["tool-py"],
        }],
        "environments": [{
            "environment_id": "python-main", "kind": "python",
            "identity": {"implementation_version": "3.10"},
        }],
        "dependencies": [{
            "tool_name": "read_file", "artifact_ids": ["tool-py"],
            "shared_component_ids": [], "environment_ids": ["python-main"],
            "external_dependency_ids": ["dep-jsonschema"],
        }],
        "python_runtime": {
            "runtime_id": "runtime-main", "environment_id": "python-main",
            "identity": {
                "implementation": "CPython", "version": "3.10.12",
                "cache_tag": "cpython-310", "sys_platform": "linux",
                "machine": "x86_64", "soabi": "cpython-310-x86_64-linux-gnu",
                "executable": "/opt/ilan/.venv/bin/python3.10",
                "prefix": "/opt/ilan/.venv",
            },
            "stdlib_allowlist": ["json", "pathlib"],
            "modules": [{"module_name": "ilan_tool", "artifact_id": "tool-py", "kind": "module"}],
            "resources": [],
            "external_dependencies": [{
                "dependency_id": "dep-jsonschema", "distribution_name": "jsonschema",
                "version": "4.25.1", "wheel_artifact_id": "wheel-jsonschema",
                "wheel_sha256": "b" * 64, "import_names": ["jsonschema"],
            }],
            "inventory_artifact_id": "inventory",
        },
    }
    inventory = {
        "inventory_version": 1,
        "environment_id": "python-main",
        "files": [
            {"path": "lib/python3.10/site-packages/jsonschema/__init__.py",
             "distribution_id": "dep-jsonschema", "sha256": H},
            {"path": "lib/python3.10/site-packages/jsonschema-4.25.1.dist-info/METADATA",
             "distribution_id": "dep-jsonschema", "sha256": "e" * 64},
        ],
        "scan_roots": ["lib/python3.10/site-packages"],
    }
    return manifest, inventory


def test_manifest_v2_and_inventory_valid_pair_pass():
    manifest, inventory = valid_pair()
    validate_manifest_and_inventory_v2(manifest, inventory)


def test_runtime_only_external_dependencies_are_valid_without_tools():
    manifest, inventory = valid_pair()
    manifest["tools"] = []
    manifest["dependencies"] = []
    manifest["python_runtime"]["runtime_dependency_ids"] = ["dep-jsonschema"]
    validate_manifest_and_inventory_v2(manifest, inventory)


def test_manifest_v2_rejects_unknown_runtime_dependency_reference():
    manifest, _ = valid_pair()
    manifest["python_runtime"]["runtime_dependency_ids"] = ["missing"]
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code == "DEP-003"


def test_manifest_v2_rejects_dependency_with_multiple_owners():
    manifest, _ = valid_pair()
    manifest["python_runtime"]["runtime_dependency_ids"] = ["dep-jsonschema"]
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code == "DEP-003"


def test_manifest_v2_rejects_external_dependency_without_owner():
    manifest, _ = valid_pair()
    manifest["dependencies"][0]["external_dependency_ids"] = []
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code == "DEP-003"


def test_manifest_v2_parser_accepts_valid_json_and_rejects_duplicate_keys():
    manifest, _ = valid_pair()
    assert parse_manifest_v2_json(json.dumps(manifest))["manifest_version"] == 2
    with pytest.raises(ManifestV2ValidationError, match="Duplicate JSON object key"):
        parse_manifest_v2_json('{"manifest_version":2,"manifest_version":2}')


def test_inventory_parser_rejects_duplicate_keys():
    with pytest.raises(PythonRuntimeInventoryValidationError, match="Duplicate JSON object key"):
        parse_python_runtime_inventory_v1_json('{"inventory_version":1,"inventory_version":1}')


def test_manifest_v2_requires_wheel_artifact_reference():
    manifest, _ = valid_pair()
    del manifest["python_runtime"]["external_dependencies"][0]["wheel_artifact_id"]
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code == "SCH-001"


def test_manifest_v2_rejects_wheel_hash_mismatch():
    manifest, _ = valid_pair()
    manifest["python_runtime"]["external_dependencies"][0]["wheel_sha256"] = "f" * 64
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code == "DEP-002"


def test_manifest_v2_rejects_missing_wheel_artifact():
    manifest, _ = valid_pair()
    manifest["python_runtime"]["external_dependencies"][0]["wheel_artifact_id"] = "missing-wheel"
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code == "REF-001"


def test_manifest_v2_rejects_python_runtime_pointing_to_non_python_environment():
    manifest, _ = valid_pair()
    manifest["environments"][0]["kind"] = "system"
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code == "PYR-001"


def test_manifest_v2_rejects_unknown_dependency_reference():
    manifest, _ = valid_pair()
    manifest["dependencies"][0]["external_dependency_ids"] = ["missing"]
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code == "DEP-003"


def test_manifest_v2_rejects_pep503_distribution_collision():
    manifest, _ = valid_pair()
    manifest["python_runtime"]["external_dependencies"][0]["distribution_name"] = "json_schema"
    other = copy.deepcopy(manifest["python_runtime"]["external_dependencies"][0])
    other.update({
        "dependency_id": "dep-json-schema", "distribution_name": "Json-Schema",
        "wheel_artifact_id": "wheel-jsonschema", "import_names": ["json_schema"],
    })
    manifest["python_runtime"]["external_dependencies"].append(other)
    manifest["dependencies"][0]["external_dependency_ids"].append("dep-json-schema")
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code == "DEP-001"


def test_manifest_v2_rejects_module_artifact_path_mismatch():
    manifest, _ = valid_pair()
    manifest["artifacts"][0]["path"] = "wrong.py"
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code == "MOD-001"


def test_manifest_v2_rejects_module_parent_conflict():
    manifest, _ = valid_pair()
    manifest["python_runtime"]["modules"].append({
        "module_name": "ilan_tool.child", "artifact_id": "tool-py", "kind": "module"
    })
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code in {"MOD-001", "DUP-001"}


def test_manifest_v2_rejects_resource_without_declared_package():
    manifest, _ = valid_pair()
    manifest["python_runtime"]["resources"].append({
        "package_name": "unknown_pkg", "relative_path": "data.json", "artifact_id": "tool-py"
    })
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code == "RES-001"


def test_inventory_allows_exact_file_entries_outside_scan_roots():
    manifest, inventory = valid_pair()
    inventory["files"][0]["path"] = "bin/jsonschema"
    validate_python_runtime_inventory_v1(inventory, manifest)


def test_inventory_rejects_overlapping_scan_roots():
    _, inventory = valid_pair()
    inventory["scan_roots"].append("lib/python3.10/site-packages/jsonschema")
    with pytest.raises(PythonRuntimeInventoryValidationError) as exc:
        validate_python_runtime_inventory_v1(inventory)
    assert exc.value.code == "INV-004"


def test_inventory_rejects_unknown_or_missing_distribution_owners():
    manifest, inventory = valid_pair()
    inventory["files"][0]["distribution_id"] = "unknown"
    with pytest.raises(PythonRuntimeInventoryValidationError) as exc:
        validate_python_runtime_inventory_v1(inventory, manifest)
    assert exc.value.code == "INV-004"
    inventory["files"][0]["distribution_id"] = "dep-jsonschema"
    manifest["python_runtime"]["external_dependencies"].append({
        "dependency_id": "dep-extra", "distribution_name": "extra-package",
        "version": "1.0", "wheel_artifact_id": "wheel-jsonschema",
        "wheel_sha256": "b" * 64, "import_names": ["extra_package"],
    })
    manifest["dependencies"][0]["external_dependency_ids"].append("dep-extra")
    with pytest.raises(PythonRuntimeInventoryValidationError) as exc:
        validate_python_runtime_inventory_v1(inventory, manifest)
    assert exc.value.code == "INV-002"


def test_inventory_rejects_duplicate_paths_and_noncanonical_paths():
    _, inventory = valid_pair()
    inventory["files"].append(dict(inventory["files"][0]))
    with pytest.raises(PythonRuntimeInventoryValidationError) as exc:
        validate_python_runtime_inventory_v1(inventory)
    assert exc.value.code == "INV-002"
    inventory["files"].pop()
    inventory["files"][0]["path"] = "../escape"
    with pytest.raises(PythonRuntimeInventoryValidationError) as exc:
        validate_python_runtime_inventory_v1(inventory)
    assert exc.value.code == "SCH-002"


def test_manifest_version_dispatch_keeps_v1_and_v2_separate():
    manifest, _ = valid_pair()
    validate_manifest_by_version(manifest)
    v1 = {
        "manifest_version": 1, "build_id": "build-v1", "source_commit": "a" * 40,
        "created_at": "2026-12-16T10:00:00Z",
        "signing": {"algorithm": "Ed25519", "key_id": "test-key"},
        "artifacts": [{"artifact_id": "a1", "path": "tool.py", "sha256": "b" * 64}],
        "shared_components": [],
        "tools": [{"name": "tool", "version": "1.0", "definition_hash": "c" * 64,
                   "implementation_hash": "d" * 64, "artifact_ids": ["a1"]}],
        "environments": [{"environment_id": "py", "kind": "python", "identity": "CPython 3.10"}],
        "dependencies": [{"tool_name": "tool", "artifact_ids": ["a1"],
                          "shared_component_ids": [], "environment_ids": ["py"]}],
    }
    validate_manifest_by_version(v1)
    unsupported = dict(manifest, manifest_version=3)
    with pytest.raises(ManifestVersionError):
        validate_manifest_by_version(unsupported)


@pytest.mark.parametrize("field", ["executable", "prefix"])
@pytest.mark.parametrize("value", ["/opt/ilan/../escape", "/opt//ilan/python", "relative/python"])
def test_manifest_v2_rejects_noncanonical_runtime_paths(field, value):
    manifest, _ = valid_pair()
    manifest["python_runtime"]["identity"][field] = value
    with pytest.raises(ManifestV2ValidationError) as exc:
        validate_manifest_v2(manifest)
    assert exc.value.code in {"SCH-001", "PYR-002"}
