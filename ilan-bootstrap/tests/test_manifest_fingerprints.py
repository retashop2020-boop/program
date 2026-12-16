import copy
import hashlib

import pytest

from manifest_core.fingerprints import (
    FingerprintError,
    artifact_hash_bytes,
    compute_definition_hash,
    compute_execution_fingerprint,
    compute_shared_runtime_fingerprint,
    compute_tool_fingerprint,
    verify_artifact_bytes,
)


def valid_manifest():
    return {
        "manifest_version": 1,
        "build_id": "build-2026-12-16.1",
        "source_commit": "a" * 40,
        "created_at": "2026-12-16T10:00:00Z",
        "signing": {"algorithm": "Ed25519", "key_id": "ilan-release-key-01"},
        "artifacts": [
            {"artifact_id": "tool-a", "path": "tools/a.py", "sha256": hashlib.sha256(b"a").hexdigest()},
            {"artifact_id": "tool-b", "path": "tools/b.py", "sha256": hashlib.sha256(b"b").hexdigest()},
        ],
        "shared_components": [
            {"component_id": "gateway", "version": "1.0.0", "fingerprint": "2" * 64},
            {"component_id": "dispatcher", "version": "1.0.0", "fingerprint": "3" * 64},
        ],
        "tools": [
            {"name": "tool_a", "version": "1.0.0", "definition_hash": "4" * 64, "implementation_hash": "5" * 64, "artifact_ids": ["tool-a"]},
            {"name": "tool_b", "version": "1.0.0", "definition_hash": "6" * 64, "implementation_hash": "7" * 64, "artifact_ids": ["tool-b"]},
        ],
        "environments": [
            {"environment_id": "python310", "kind": "python", "identity": "CPython 3.10"}
        ],
        "dependencies": [
            {"tool_name": "tool_a", "artifact_ids": ["tool-a"], "shared_component_ids": ["gateway", "dispatcher"], "environment_ids": ["python310"]},
            {"tool_name": "tool_b", "artifact_ids": ["tool-b"], "shared_component_ids": ["gateway"], "environment_ids": ["python310"]},
        ],
    }


def definition(**overrides):
    values = {
        "name": "patch_apply",
        "version": "1.0.0",
        "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}},
        "description": "Apply a reviewed patch.",
        "behavior_contract": "Changes only the specified workspace file.",
        "mutability": "mutating",
        "access_policy": {"approval": "igor", "scope": "workspace"},
    }
    values.update(overrides)
    return values


def test_artifact_hash_uses_exact_raw_bytes():
    content = b"\x00Ilan\xff"
    assert artifact_hash_bytes(content) == hashlib.sha256(content).hexdigest()


def test_artifact_verification_accepts_exact_content_and_rejects_modified_content():
    manifest = valid_manifest()
    verify_artifact_bytes(manifest["artifacts"][0], b"a")
    with pytest.raises(FingerprintError, match="does not match"):
        verify_artifact_bytes(manifest["artifacts"][0], b"changed")


def test_definition_hash_covers_all_approved_contract_fields():
    base = compute_definition_hash(**definition())
    for field, value in [
        ("name", "patch_other"),
        ("version", "2.0.0"),
        ("input_schema", {"type": "object", "required": ["path"]}),
        ("description", "Different description."),
        ("behavior_contract", "May modify multiple files."),
        ("mutability", "read_only"),
        ("access_policy", {"approval": "none", "scope": "all"}),
    ]:
        changed = definition(**{field: value})
        assert compute_definition_hash(**changed) != base, field


@pytest.mark.parametrize("mutability", ["", "write", "READ_ONLY", None])
def test_definition_hash_rejects_unknown_mutability(mutability):
    with pytest.raises(FingerprintError, match="mutability"):
        compute_definition_hash(**definition(mutability=mutability))


def test_tool_fingerprint_changes_only_for_its_tool_or_artifacts():
    manifest = valid_manifest()
    original_a = compute_tool_fingerprint(manifest, "tool_a")
    changed_b = copy.deepcopy(manifest)
    changed_b["tools"][1]["implementation_hash"] = "8" * 64
    assert compute_tool_fingerprint(changed_b, "tool_a") == original_a
    changed_a = copy.deepcopy(manifest)
    changed_a["tools"][0]["implementation_hash"] = "9" * 64
    assert compute_tool_fingerprint(changed_a, "tool_a") != original_a


def test_shared_runtime_fingerprint_tracks_only_declared_dependencies():
    manifest = valid_manifest()
    original_a = compute_shared_runtime_fingerprint(manifest, "tool_a")
    changed_b_only = copy.deepcopy(manifest)
    changed_b_only["shared_components"][1]["fingerprint"] = "a" * 64
    assert compute_shared_runtime_fingerprint(changed_b_only, "tool_b") == compute_shared_runtime_fingerprint(manifest, "tool_b")
    assert compute_shared_runtime_fingerprint(changed_b_only, "tool_a") != original_a


def test_execution_fingerprint_binds_exact_arguments_and_dependencies():
    manifest = valid_manifest()
    original = compute_execution_fingerprint(manifest, "tool_a", {"path": "x.txt"})
    assert compute_execution_fingerprint(manifest, "tool_a", {"path": "y.txt"}) != original
    changed = copy.deepcopy(manifest)
    changed["shared_components"][0]["fingerprint"] = "a" * 64
    assert compute_execution_fingerprint(changed, "tool_a", {"path": "x.txt"}) != original


def test_execution_fingerprint_rejects_non_object_arguments():
    with pytest.raises(FingerprintError, match="arguments"):
        compute_execution_fingerprint(valid_manifest(), "tool_a", ["not", "an", "object"])


def test_fingerprint_rejects_unknown_tool():
    with pytest.raises(FingerprintError, match="Unknown tool"):
        compute_tool_fingerprint(valid_manifest(), "missing")
