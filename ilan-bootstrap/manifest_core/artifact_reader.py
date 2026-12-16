from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ArtifactReadError(ValueError):
    """Raised when a release artifact cannot be safely opened or verified."""


@dataclass(frozen=True)
class VerifiedArtifact:
    """Immutable bytes read from one safely opened file descriptor."""

    artifact_id: str
    path: str
    sha256: str
    content: bytes


def _validate_relative_artifact_path(value: Any) -> tuple[str, ...]:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ArtifactReadError("Artifact path must be a non-empty relative path")
    if value.startswith("/") or "\\" in value:
        raise ArtifactReadError("Artifact path must use normalized relative POSIX syntax")
    parts = value.split("/")
    if any(part in {"", ".", ".."} for part in parts) or ":" in parts[0]:
        raise ArtifactReadError("Artifact path contains an unsafe path component")
    return tuple(parts)


class ArtifactReader:
    """Read files beneath a pinned POSIX release root without following symlinks."""

    def __init__(self, release_root: str | os.PathLike[str]):
        if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
            raise ArtifactReadError("Secure ArtifactReader currently requires POSIX O_NOFOLLOW")
        root = Path(release_root)
        if not root.is_absolute() or any(part in {".", ".."} for part in root.parts[1:]):
            raise ArtifactReadError("Release root must be an absolute normalized path")
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        if hasattr(os, "O_CLOEXEC"):
            flags |= os.O_CLOEXEC
        current_fd = os.open("/", flags)
        try:
            for part in root.parts[1:]:
                next_fd = os.open(part, flags, dir_fd=current_fd)
                os.close(current_fd)
                current_fd = next_fd
            self._root_fd = current_fd
        except OSError as exc:
            os.close(current_fd)
            raise ArtifactReadError(f"Cannot securely open release root: {exc}") from exc
        self._closed = False

    def close(self) -> None:
        if not self._closed:
            os.close(self._root_fd)
            self._closed = True

    def __enter__(self) -> "ArtifactReader":
        if self._closed:
            raise ArtifactReadError("ArtifactReader is closed")
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()

    def read_raw(self, artifact_id: str, relative_path: str) -> VerifiedArtifact:
        """Read and hash exact file bytes; intended for trusted build collection."""
        if self._closed:
            raise ArtifactReadError("ArtifactReader is closed")
        if not isinstance(artifact_id, str) or not artifact_id:
            raise ArtifactReadError("Artifact ID must be a non-empty string")
        parts = _validate_relative_artifact_path(relative_path)
        current_fd = self._root_fd
        opened_fds: list[int] = []
        try:
            for part in parts[:-1]:
                flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                if hasattr(os, "O_CLOEXEC"):
                    flags |= os.O_CLOEXEC
                current_fd = os.open(part, flags, dir_fd=current_fd)
                opened_fds.append(current_fd)

            flags = os.O_RDONLY | os.O_NOFOLLOW
            if hasattr(os, "O_CLOEXEC"):
                flags |= os.O_CLOEXEC
            if hasattr(os, "O_NONBLOCK"):
                flags |= os.O_NONBLOCK
            file_fd = os.open(parts[-1], flags, dir_fd=current_fd)
            opened_fds.append(file_fd)
            if not stat.S_ISREG(os.fstat(file_fd).st_mode):
                raise ArtifactReadError("Artifact target is not a regular file")

            chunks: list[bytes] = []
            digest = hashlib.sha256()
            while True:
                chunk = os.read(file_fd, 1024 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
                digest.update(chunk)
            return VerifiedArtifact(artifact_id, relative_path, digest.hexdigest(), b"".join(chunks))
        except ArtifactReadError:
            raise
        except OSError as exc:
            raise ArtifactReadError(f"Cannot safely read artifact {relative_path!r}: {exc}") from exc
        finally:
            for fd in reversed(opened_fds):
                os.close(fd)

    def read_verified(self, artifact: dict[str, Any]) -> VerifiedArtifact:
        if not isinstance(artifact, dict):
            raise ArtifactReadError("Artifact record must be an object")
        expected_hash = artifact.get("sha256")
        if (
            not isinstance(expected_hash, str)
            or len(expected_hash) != 64
            or any(char not in "0123456789abcdef" for char in expected_hash)
        ):
            raise ArtifactReadError("Artifact record must contain a lowercase SHA-256 digest")
        result = self.read_raw(artifact.get("artifact_id"), artifact.get("path"))
        if result.sha256 != expected_hash:
            raise ArtifactReadError("Artifact content hash does not match Manifest")
        return result
