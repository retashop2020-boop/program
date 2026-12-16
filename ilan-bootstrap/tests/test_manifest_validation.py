import json

import pytest

from manifest_core.validation import (
    ManifestValidationError,
    parse_manifest_json,
    validate_manifest,
)


def valid_manifest():
    return {
        "manifest_version": 1,
        "build_id": "build-2026-12-16.1",
        "source_commit": "a" * 40,
        "created_at": "2026-12-16T10:00:00Z",
        "signing": {"algorithm": "Ed25519", "key_id": "ilan-release-key-01"},
        "artifacts": [
            {"artifact_id": "bootstrap", "path": "ilan-bootstrap/main.py", "sha256": "1" * 64}
        ],
        "shared_components": [
            {"component_id": "gateway", "version": "1.0.0", "fingerprint": "2" * 64}
        ],
        "tools": [
            {
                "name": "patch_apply",
                "version": "1.0.0",
                "definition_hash": "3" * 64,
                "implementation_hash": "4" * 64,
                "artifact_ids": ["bootstrap"],
            }
        ],
        "environments": [
            {"environment_id": "python310", "kind": "python", "identity": "CPython 3.10"}
        ],
        "dependencies": [
            {
                "tool_name": "patch_apply",
                "artifact_ids": ["bootstrap"],
                "shared_component_ids": ["gateway"],
                "environment_ids": ["python310"],
            }
        ],
    }


def test_valid_manifest_passes_schema_and_reference_validation():
    validate_manifest(valid_manifest())


def test_parser_rejects_duplicate_object_keys_before_dictionary_conversion():
    raw = '{"manifest_version":1,"manifest_version":1}'
    with pytest.raises(ManifestValidationError, match="Duplicate JSON object key"):
        parse_manifest_json(raw)


def test_parser_rejects_invalid_utf8_and_non_json_constants():
    with pytest.raises(ManifestValidationError):
        parse_manifest_json(b"\xff")
    with pytest.raises(ManifestValidationError, match="numeric constant"):
        parse_manifest_json('{"value":NaN}')


@pytest.mark.parametrize("path", ["/etc/passwd", "../secret", "a/../secret", "C:/secret", "a\\\\b"])
def test_manifest_rejects_unsafe_artifact_paths(path):
    manifest = valid_manifest()
    manifest["artifacts"][0]["path"] = path
    with pytest.raises(ManifestValidationError):
        validate_manifest(manifest)


def test_manifest_rejects_unknown_dependency_reference():
    manifest = valid_manifest()
    manifest["dependencies"][0]["shared_component_ids"] = ["not-in-manifest"]
    with pytest.raises(ManifestValidationError, match="unknown IDs"):
        validate_manifest(manifest)


def test_manifest_requires_one_dependency_node_per_tool():
    manifest = valid_manifest()
    manifest["dependencies"] = []
    with pytest.raises(ManifestValidationError, match="each tool exactly once"):
        validate_manifest(manifest)


def test_manifest_rejects_duplicate_artifact_ids():
    manifest = valid_manifest()
    manifest["artifacts"].append(dict(manifest["artifacts"][0]))
    with pytest.raises(ManifestValidationError, match="Duplicate artifact_id"):
        validate_manifest(manifest)


def test_docker_environment_requires_image_digest():
    manifest = valid_manifest()
    manifest["environments"][0] = {
        "environment_id": "docker-tests",
        "kind": "docker",
        "identity": "test image",
    }
    manifest["dependencies"][0]["environment_ids"] = ["docker-tests"]
    with pytest.raises(ManifestValidationError):
        validate_manifest(manifest)


def test_parser_validates_manifest_after_loading():
    raw = json.dumps(valid_manifest())
    assert parse_manifest_json(raw)["build_id"] == "build-2026-12-16.1"


def test_manifest_rejects_duplicate_artifact_paths():
    manifest = valid_manifest()
    manifest["artifacts"].append({
        "artifact_id": "second",
        "path": manifest["artifacts"][0]["path"],
        "sha256": "5" * 64,
    })
    manifest["tools"][0]["artifact_ids"].append("second")
    manifest["dependencies"][0]["artifact_ids"].append("second")
    with pytest.raises(ManifestValidationError, match="Duplicate artifact path"):
        validate_manifest(manifest)


def test_manifest_rejects_artifact_file_directory_prefix_conflict():
    manifest = valid_manifest()
    manifest["artifacts"].append({
        "artifact_id": "nested",
        "path": "ilan-bootstrap/main.py/child.py",
        "sha256": "5" * 64,
    })
    manifest["tools"][0]["artifact_ids"].append("nested")
    manifest["dependencies"][0]["artifact_ids"].append("nested")
    with pytest.raises(ManifestValidationError, match="directory prefix"):
        validate_manifest(manifest)


@pytest.mark.parametrize("reserved_path", ["manifest.json", "manifest.sig"])
def test_manifest_rejects_reserved_release_control_paths(reserved_path):
    manifest = valid_manifest()
    manifest["artifacts"][0]["path"] = reserved_path
    with pytest.raises(ManifestValidationError, match="reserved Release control"):
        validate_manifest(manifest)
