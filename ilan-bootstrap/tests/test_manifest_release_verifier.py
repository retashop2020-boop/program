import base64
from datetime import datetime, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from manifest_core.build import ArtifactCollector, ManifestBuilder
from manifest_core.release import ReleaseAssembler
from manifest_core.release_verifier import ReleaseVerifier, ReleaseVerificationError

NOW=datetime(2026,12,16,12,0,tzinfo=timezone.utc)
TEST_KEY=Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
PUBLIC=TEST_KEY.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)

def trust(status="active", valid_until=None):
    return {"trust_config_version":1,"keys":[{
        "key_id":"verifier-test-key","algorithm":"Ed25519",
        "public_key":base64.b64encode(PUBLIC).decode("ascii"),
        "status":status,"valid_from":"2026-12-01T00:00:00Z","valid_until":valid_until
    }]}

def build_release(tmp_path):
    source=tmp_path/"source"; source.mkdir()
    (source/"pkg").mkdir()
    (source/"pkg"/"tool.py").write_bytes(b"tool bytes\n")
    collected=ArtifactCollector(source).collect([{"artifact_id":"tool-py","path":"pkg/tool.py"}])
    spec={
        "build_id":"verifier-test","source_commit":"c"*40,"created_at":"2026-12-16T10:00:00Z",
        "key_id":"verifier-test-key","shared_components":[],
        "tools":[{
            "name":"read_file","version":"1.0.0","artifact_ids":["tool-py"],
            "definition":{
                "name":"read_file","version":"1.0.0",
                "input_schema":{"type":"object","properties":{"path":{"type":"string"}}},
                "description":"Read a file.","behavior_contract":"Reads without mutation.",
                "mutability":"read_only","access_policy":{"approval":"none","scope":"workspace"}
            }
        }],
        "environments":[{"environment_id":"py","kind":"python","identity":"CPython 3.10"}],
        "dependencies":[{"tool_name":"read_file","artifact_ids":["tool-py"],"shared_component_ids":[],"environment_ids":["py"]}]
    }
    build=ManifestBuilder().build(spec,collected)
    dest=tmp_path/"release"
    ReleaseAssembler().assemble(build,dest,TEST_KEY,trust(),now=NOW)
    return dest

def test_verifier_accepts_valid_release_and_returns_verified_bytes(tmp_path):
    release=build_release(tmp_path)
    result=ReleaseVerifier().verify(release,trust(),now=NOW)
    assert result.manifest["build_id"]=="verifier-test"
    assert result.artifacts["tool-py"].content==b"tool bytes\n"
    assert result.files==("manifest.json","manifest.sig","pkg/tool.py")

def test_verifier_rejects_modified_artifact(tmp_path):
    release=build_release(tmp_path)
    (release/"pkg"/"tool.py").write_bytes(b"changed")
    with pytest.raises(ReleaseVerificationError,match="does not match"):
        ReleaseVerifier().verify(release,trust(),now=NOW)

def test_verifier_rejects_extra_and_missing_files(tmp_path):
    release=build_release(tmp_path)
    (release/"extra.txt").write_text("extra")
    with pytest.raises(ReleaseVerificationError,match="file set mismatch"):
        ReleaseVerifier().verify(release,trust(),now=NOW)
    (release/"extra.txt").unlink()
    (release/"pkg"/"tool.py").unlink()
    with pytest.raises(ReleaseVerificationError,match="file set mismatch"):
        ReleaseVerifier().verify(release,trust(),now=NOW)

def test_verifier_rejects_symlink_and_special_entries(tmp_path):
    release=build_release(tmp_path)
    (release/"extra-link").symlink_to(release/"manifest.json")
    with pytest.raises(ReleaseVerificationError,match="Symlink"):
        ReleaseVerifier().verify(release,trust(),now=NOW)

def test_verifier_rejects_revoked_or_expired_trust_key(tmp_path):
    release=build_release(tmp_path)
    with pytest.raises(ReleaseVerificationError,match="revoked"):
        ReleaseVerifier().verify(release,trust(status="revoked"),now=NOW)
    with pytest.raises(ReleaseVerificationError,match="expired"):
        ReleaseVerifier().verify(release,trust(valid_until="2026-12-10T00:00:00Z"),now=NOW)

def test_verifier_rejects_signature_and_manifest_tampering(tmp_path):
    release=build_release(tmp_path)
    (release/"manifest.sig").write_text(base64.b64encode(b"x"*64).decode("ascii"))
    with pytest.raises(ReleaseVerificationError):
        ReleaseVerifier().verify(release,trust(),now=NOW)

def test_verifier_rejects_noncanonical_manifest(tmp_path):
    release=build_release(tmp_path)
    raw=(release/"manifest.json").read_bytes()
    (release/"manifest.json").write_bytes(raw+b" ")
    with pytest.raises(ReleaseVerificationError):
        ReleaseVerifier().verify(release,trust(),now=NOW)

def test_verifier_rejects_missing_control_file(tmp_path):
    release=build_release(tmp_path)
    (release/"manifest.sig").unlink()
    with pytest.raises(ReleaseVerificationError,match="Missing control"):
        ReleaseVerifier().verify(release,trust(),now=NOW)

def test_verifier_rejects_invalid_trust_configuration(tmp_path):
    release=build_release(tmp_path)
    with pytest.raises(ReleaseVerificationError):
        ReleaseVerifier().verify(release,b'{"trust_config_version":1,"keys":[],"keys":[]}',now=NOW)

def test_verifier_rejects_symlinked_release_root(tmp_path):
    release=build_release(tmp_path)
    link=tmp_path/"release-link"
    link.symlink_to(release,target_is_directory=True)
    with pytest.raises(ReleaseVerificationError):
        ReleaseVerifier().verify(link,trust(),now=NOW)

def test_verifier_rejects_symlinked_parent_directory(tmp_path):
    release=build_release(tmp_path)
    real=tmp_path/"real"; real.mkdir()
    (real/"linked").symlink_to(release/"pkg",target_is_directory=True)
    (release/"pkg"/"tool.py").unlink()
    (release/"linked").symlink_to(real/"linked",target_is_directory=True)
    with pytest.raises(ReleaseVerificationError):
        ReleaseVerifier().verify(release,trust(),now=NOW)

def test_verifier_rejects_fifo_and_non_regular_entries(tmp_path):
    import os
    release=build_release(tmp_path)
    os.mkfifo(release/"unexpected-pipe")
    with pytest.raises(ReleaseVerificationError,match="Non-regular"):
        ReleaseVerifier().verify(release,trust(),now=NOW)
