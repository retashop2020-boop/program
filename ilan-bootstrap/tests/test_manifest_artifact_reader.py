import hashlib
import os

import pytest

from manifest_core.artifact_reader import ArtifactReadError, ArtifactReader


pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX openat/O_NOFOLLOW required")


def record(path, content, artifact_id="sample"):
    return {
        "artifact_id": artifact_id,
        "path": path,
        "sha256": hashlib.sha256(content).hexdigest(),
    }


def test_reads_and_returns_the_exact_verified_bytes(tmp_path):
    payload = b"\x00Ilan artifact\xff\n"
    (tmp_path / "module.py").write_bytes(payload)
    with ArtifactReader(tmp_path) as reader:
        verified = reader.read_verified(record("module.py", payload))
    assert verified.content == payload
    assert verified.sha256 == hashlib.sha256(verified.content).hexdigest()
    assert verified.artifact_id == "sample"


def test_rejects_modified_file_contents(tmp_path):
    (tmp_path / "module.py").write_bytes(b"changed")
    with ArtifactReader(tmp_path) as reader:
        with pytest.raises(ArtifactReadError, match="does not match"):
            reader.read_verified(record("module.py", b"expected"))


@pytest.mark.parametrize("path", [
    "../outside.txt",
    "/etc/passwd",
    "a/../../outside.txt",
    "./module.py",
    "a//module.py",
    r"a\module.py",
    "C:/module.py",
    "",
])
def test_rejects_unsafe_relative_paths(tmp_path, path):
    with ArtifactReader(tmp_path) as reader:
        with pytest.raises(ArtifactReadError):
            reader.read_verified({"artifact_id": "x", "path": path, "sha256": "0" * 64})


def test_rejects_symlink_as_final_artifact(tmp_path):
    outside = tmp_path.parent / (tmp_path.name + "-outside")
    outside.write_bytes(b"outside")
    (tmp_path / "linked.py").symlink_to(outside)
    with ArtifactReader(tmp_path) as reader:
        with pytest.raises(ArtifactReadError):
            reader.read_verified(record("linked.py", b"outside"))


def test_rejects_symlink_in_intermediate_directory(tmp_path):
    outside = tmp_path.parent / (tmp_path.name + "-outside-dir")
    outside.mkdir()
    (outside / "module.py").write_bytes(b"outside")
    (tmp_path / "linked").symlink_to(outside, target_is_directory=True)
    with ArtifactReader(tmp_path) as reader:
        with pytest.raises(ArtifactReadError):
            reader.read_verified(record("linked/module.py", b"outside"))


def test_rejects_non_regular_artifact(tmp_path):
    (tmp_path / "subdir").mkdir()
    with ArtifactReader(tmp_path) as reader:
        with pytest.raises(ArtifactReadError):
            reader.read_verified({"artifact_id": "x", "path": "subdir", "sha256": "0" * 64})


def test_rejects_symlink_release_root(tmp_path):
    real_root = tmp_path / "real"
    real_root.mkdir()
    linked_root = tmp_path / "linked-root"
    linked_root.symlink_to(real_root, target_is_directory=True)
    with pytest.raises(ArtifactReadError):
        ArtifactReader(linked_root)


def test_rejects_symlink_in_release_root_ancestor(tmp_path):
    real_parent = tmp_path / "real-parent"
    real_parent.mkdir()
    release = real_parent / "release"
    release.mkdir()
    linked_parent = tmp_path / "linked-parent"
    linked_parent.symlink_to(real_parent, target_is_directory=True)
    with pytest.raises(ArtifactReadError):
        ArtifactReader(linked_parent / "release")


def test_reader_rejects_use_after_close(tmp_path):
    reader = ArtifactReader(tmp_path)
    reader.close()
    with pytest.raises(ArtifactReadError, match="closed"):
        reader.read_verified(record("x.py", b"x"))
