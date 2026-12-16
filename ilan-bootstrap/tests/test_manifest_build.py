import hashlib
import os

import pytest

from manifest_core.build import ArtifactCollector, BuildManifestError, ManifestBuilder


def build_spec():
    return {
        "build_id": "build-test-01",
        "source_commit": "a" * 40,
        "created_at": "2026-12-16T10:00:00Z",
        "key_id": "ilan-release-key-01",
        "shared_components": [
            {"component_id": "gateway", "version": "1.0.0", "artifact_ids": ["gateway-py"]}
        ],
        "tools": [
            {
                "name": "read_file",
                "version": "1.0.0",
                "artifact_ids": ["read-py"],
                "definition": {
                    "name": "read_file",
                    "version": "1.0.0",
                    "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}},
                    "description": "Read a workspace file.",
                    "behavior_contract": "Returns file text without changing files.",
                    "mutability": "read_only",
                    "access_policy": {"approval": "none", "scope": "workspace"},
                },
            }
        ],
        "environments": [
            {"environment_id": "python310", "kind": "python", "identity": "CPython 3.10"}
        ],
        "dependencies": [
            {
                "tool_name": "read_file",
                "artifact_ids": ["read-py"],
                "shared_component_ids": ["gateway"],
                "environment_ids": ["python310"],
            }
        ],
    }


def write_release(root):
    (root / "tools").mkdir()
    (root / "shared").mkdir()
    (root / "tools" / "read_file.py").write_bytes(b"read implementation")
    (root / "shared" / "gateway.py").write_bytes(b"gateway implementation")
    return [
        {"artifact_id": "read-py", "path": "tools/read_file.py"},
        {"artifact_id": "gateway-py", "path": "shared/gateway.py"},
    ]


def test_collector_reads_only_declared_files_and_hashes_exact_bytes(tmp_path):
    specs = write_release(tmp_path)
    collected = ArtifactCollector(tmp_path).collect(specs)
    assert collected["read-py"].content == b"read implementation"
    assert collected["read-py"].sha256 == hashlib.sha256(b"read implementation").hexdigest()
    assert set(collected) == {"read-py", "gateway-py"}


def test_collector_rejects_duplicate_ids_and_paths(tmp_path):
    specs = write_release(tmp_path)
    with pytest.raises(BuildManifestError, match="unique"):
        ArtifactCollector(tmp_path).collect(specs + [dict(specs[0], artifact_id="other")])


@pytest.mark.parametrize("bad_path", ["../secret", "/etc/passwd", "tools//read_file.py", "tools/../x"])
def test_collector_rejects_unsafe_paths(tmp_path, bad_path):
    write_release(tmp_path)
    with pytest.raises(BuildManifestError):
        ArtifactCollector(tmp_path).collect([{"artifact_id": "x", "path": bad_path}])


def test_collector_rejects_symlinked_artifact_and_parent(tmp_path):
    write_release(tmp_path)
    (tmp_path / "tools" / "link.py").symlink_to(tmp_path / "tools" / "read_file.py")
    with pytest.raises(BuildManifestError):
        ArtifactCollector(tmp_path).collect([{"artifact_id": "x", "path": "tools/link.py"}])

    other = tmp_path / "other"
    other.mkdir()
    (other / "real.py").write_bytes(b"data")
    root = tmp_path / "root"
    root.mkdir()
    (root / "linked").symlink_to(other, target_is_directory=True)
    with pytest.raises(BuildManifestError):
        ArtifactCollector(root).collect([{"artifact_id": "x", "path": "linked/real.py"}])


def test_collector_rejects_manifest_self_reference(tmp_path):
    with pytest.raises(BuildManifestError, match="cannot be collected"):
        ArtifactCollector(tmp_path).collect([{"artifact_id": "manifest", "path": "manifest.json"}])


def test_manifest_builder_creates_valid_deterministic_manifest(tmp_path):
    specs = write_release(tmp_path)
    collected = ArtifactCollector(tmp_path).collect(specs)
    result = ManifestBuilder().build(build_spec(), collected)
    assert result.manifest["manifest_version"] == 1
    assert result.manifest["tools"][0]["name"] == "read_file"
    assert result.manifest["artifacts"][0]["artifact_id"] == "gateway-py"
    assert result.manifest_bytes.startswith(b"{")
    assert result.manifest_bytes == ManifestBuilder().build(build_spec(), collected).manifest_bytes
    assert result.artifact_contents["read-py"] == b"read implementation"


def test_builder_rejects_dependency_graph_mismatch(tmp_path):
    specs = write_release(tmp_path)
    collected = ArtifactCollector(tmp_path).collect(specs)
    spec = build_spec()
    spec["dependencies"][0]["artifact_ids"] = ["gateway-py"]
    with pytest.raises(BuildManifestError, match="valid Manifest"):
        ManifestBuilder().build(spec, collected)


def test_builder_rejects_missing_tool_artifact(tmp_path):
    specs = write_release(tmp_path)
    collected = ArtifactCollector(tmp_path).collect(specs)
    spec = build_spec()
    spec["tools"][0]["artifact_ids"] = ["missing"]
    with pytest.raises(BuildManifestError, match="uncollected"):
        ManifestBuilder().build(spec, collected)
