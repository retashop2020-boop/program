import base64
import hashlib
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from manifest_core.build import ArtifactCollector, ManifestBuilder
from manifest_core.release import ReleaseAssembler, ReleaseAssemblyError
from manifest_core.signature import verify_manifest_signature
from manifest_core.trust import validate_trusted_keys
from manifest_core.artifact_reader import ArtifactReader


NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
# Deterministic test-only key material. Never used by a production build or runtime.
TEST_PRIVATE_KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
TEST_PUBLIC_KEY = TEST_PRIVATE_KEY.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def _build_spec():
    return {
        "build_id": "release-test-01",
        "source_commit": "b" * 40,
        "created_at": "2026-12-16T10:00:00Z",
        "key_id": "ephemeral-test-key",
        "shared_components": [],
        "tools": [
            {
                "name": "read_file",
                "version": "1.0.0",
                "artifact_ids": ["tool-code"],
                "definition": {
                    "name": "read_file",
                    "version": "1.0.0",
                    "input_schema": {"type": "object", "properties": {"path": {"type": "string"}}},
                    "description": "Read a file.",
                    "behavior_contract": "Reads without mutation.",
                    "mutability": "read_only",
                    "access_policy": {"approval": "none", "scope": "workspace"},
                },
            }
        ],
        "environments": [{"environment_id": "python310", "kind": "python", "identity": "CPython 3.10"}],
        "dependencies": [
            {
                "tool_name": "read_file",
                "artifact_ids": ["tool-code"],
                "shared_component_ids": [],
                "environment_ids": ["python310"],
            }
        ],
    }


def _trusted_keys():
    import base64
    config = {
        "trust_config_version": 1,
        "keys": [{
            "key_id": "ephemeral-test-key",
            "algorithm": "Ed25519",
            "public_key": base64.b64encode(TEST_PUBLIC_KEY).decode("ascii"),
            "status": "active",
            "valid_from": "2026-12-01T00:00:00Z",
            "valid_until": None,
        }],
    }
    validate_trusted_keys(config, now=NOW)
    return config


def _build(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    (source / "read_file.py").write_bytes(b"def read_file(): return 'ok'\n")
    collected = ArtifactCollector(source).collect([
        {"artifact_id": "tool-code", "path": "read_file.py"}
    ])
    return ManifestBuilder().build(_build_spec(), collected)


def test_release_assembler_publishes_manifest_signature_and_exact_artifacts(tmp_path):
    build = _build(tmp_path)
    destination = tmp_path / "releases" / "release-001"
    destination.parent.mkdir()
    result = ReleaseAssembler().assemble(build, destination, TEST_PRIVATE_KEY, _trusted_keys(), now=NOW)

    assert result.release_path == destination
    assert (destination / "read_file.py").read_bytes() == b"def read_file(): return 'ok'\n"
    assert (destination / "manifest.json").read_bytes() == build.manifest_bytes
    signature = (destination / "manifest.sig").read_text("ascii")
    assert len(base64.b64decode(signature, validate=True)) == 64
    verify_manifest_signature(build.manifest, signature, _trusted_keys(), now=NOW)

    with ArtifactReader(destination) as reader:
        verified = reader.read_verified(build.manifest["artifacts"][0])
    assert verified.content == build.artifact_contents["tool-code"]


def test_release_assembler_refuses_existing_destination(tmp_path):
    build = _build(tmp_path)
    destination = tmp_path / "release"
    destination.mkdir()
    with pytest.raises(ReleaseAssemblyError, match="already exists"):
        ReleaseAssembler().assemble(build, destination, TEST_PRIVATE_KEY, _trusted_keys(), now=NOW)


def test_release_assembler_refuses_artifact_bytes_changed_after_build(tmp_path):
    build = _build(tmp_path)
    altered = type(build)(
        manifest=build.manifest,
        manifest_bytes=build.manifest_bytes,
        artifact_contents={"tool-code": b"tampered"},
    )
    destination = tmp_path / "release"
    with pytest.raises(ReleaseAssemblyError, match="do not match Manifest hash"):
        ReleaseAssembler().assemble(altered, destination, TEST_PRIVATE_KEY, _trusted_keys(), now=NOW)
    assert not destination.exists()


def test_release_assembler_refuses_manifest_bytes_mismatch(tmp_path):
    build = _build(tmp_path)
    altered = type(build)(
        manifest=build.manifest,
        manifest_bytes=b"{}",
        artifact_contents=build.artifact_contents,
    )
    with pytest.raises(ReleaseAssemblyError, match="do not match"):
        ReleaseAssembler().assemble(altered, tmp_path / "release", TEST_PRIVATE_KEY, _trusted_keys(), now=NOW)


def test_release_assembler_refuses_wrong_signing_key(tmp_path):
    build = _build(tmp_path)
    wrong_key = Ed25519PrivateKey.from_private_bytes(bytes(reversed(range(32))))
    destination = tmp_path / "release"
    with pytest.raises(ReleaseAssemblyError, match="signature failed trust verification"):
        ReleaseAssembler().assemble(build, destination, wrong_key, _trusted_keys(), now=NOW)
    assert not destination.exists()


def test_release_assembler_cleans_staging_directory_on_failure(tmp_path):
    build = _build(tmp_path)
    destination = tmp_path / "release"
    # Inject a reserved-path collision by changing the immutable build artifact map.
    bad_manifest = dict(build.manifest)
    bad_manifest["artifacts"] = [
        dict(build.manifest["artifacts"][0], path="manifest.json")
    ]
    from manifest_core.canonical import canonical_json
    altered = type(build)(bad_manifest, canonical_json(bad_manifest), build.artifact_contents)
    with pytest.raises(ReleaseAssemblyError):
        ReleaseAssembler().assemble(altered, destination, TEST_PRIVATE_KEY, _trusted_keys(), now=NOW)
    assert not destination.exists()
    assert not list(tmp_path.glob(".ilan-release-*"))
