from __future__ import annotations

import hashlib
import os
import shutil
import stat
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .build import BuildResult
from .canonical import canonical_json
from .signature import sign_manifest, verify_manifest_signature
from .validation import parse_manifest_json


class ReleaseAssemblyError(ValueError):
    """Raised when a signed release cannot be safely assembled."""


@dataclass(frozen=True)
class ReleaseResult:
    release_path: Path
    manifest_path: Path
    signature_path: Path
    artifact_paths: tuple[Path, ...]


def _safe_parts(value: Any) -> tuple[str, ...]:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ReleaseAssemblyError("Artifact path must be a non-empty string")
    if value.startswith("/") or "\\" in value:
        raise ReleaseAssemblyError("Artifact path must be normalized relative POSIX syntax")
    parts = tuple(value.split("/"))
    if any(part in {"", ".", ".."} for part in parts) or ":" in parts[0]:
        raise ReleaseAssemblyError("Artifact path contains an unsafe component")
    return parts


def _write_exclusive(root: Path, relative_path: str, content: bytes) -> Path:
    parts = _safe_parts(relative_path)
    parent = root
    for part in parts[:-1]:
        parent = parent / part
        parent.mkdir(mode=0o755, exist_ok=True)
        if parent.is_symlink() or not parent.is_dir():
            raise ReleaseAssemblyError("Release staging path contains a non-directory or symlink")
    target = parent / parts[-1]
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_CLOEXEC"):
        flags |= os.O_CLOEXEC
    fd = os.open(target, flags, 0o644)
    try:
        view = memoryview(content)
        while view:
            written = os.write(fd, view)
            if written <= 0:
                raise ReleaseAssemblyError("Short write while assembling release")
            view = view[written:]
        os.fsync(fd)
    finally:
        os.close(fd)
    return target


class ReleaseAssembler:
    """Assemble and atomically publish a verified, signed Release directory."""

    def assemble(
        self,
        build: BuildResult,
        destination: str | os.PathLike[str],
        private_key: Ed25519PrivateKey,
        trusted_keys: dict[str, Any],
        *,
        now: datetime | None = None,
    ) -> ReleaseResult:
        if not isinstance(build, BuildResult):
            raise ReleaseAssemblyError("build must be a BuildResult")
        if not isinstance(private_key, Ed25519PrivateKey):
            raise ReleaseAssemblyError("A supplied Ed25519 private key is required")
        try:
            manifest_bytes = canonical_json(build.manifest)
            if manifest_bytes != build.manifest_bytes:
                raise ReleaseAssemblyError("BuildResult manifest bytes do not match its manifest object")
            manifest = parse_manifest_json(manifest_bytes)
        except (TypeError, ValueError) as exc:
            if isinstance(exc, ReleaseAssemblyError):
                raise
            raise ReleaseAssemblyError(f"BuildResult contains an invalid Manifest: {exc}") from exc

        artifact_records = manifest["artifacts"]
        expected_ids = {item["artifact_id"] for item in artifact_records}
        if set(build.artifact_contents) != expected_ids:
            raise ReleaseAssemblyError("BuildResult artifact content set does not match Manifest")
        if len(expected_ids) != len(artifact_records):
            raise ReleaseAssemblyError("Manifest contains duplicate artifact IDs")

        for record in artifact_records:
            content = build.artifact_contents[record["artifact_id"]]
            if not isinstance(content, bytes):
                raise ReleaseAssemblyError("Artifact content must be immutable bytes")
            digest = hashlib.sha256(content).hexdigest()
            if digest != record["sha256"]:
                raise ReleaseAssemblyError(
                    f"Artifact bytes do not match Manifest hash: {record['artifact_id']}"
                )
            _safe_parts(record["path"])
        reserved = {"manifest.json", "manifest.sig"}
        if any(record["path"] in reserved for record in artifact_records):
            raise ReleaseAssemblyError("Artifact path collides with reserved Manifest files")

        signature = sign_manifest(manifest, private_key)
        try:
            verify_manifest_signature(manifest, signature, trusted_keys, now=now)
        except Exception as exc:
            raise ReleaseAssemblyError(f"New detached signature failed trust verification: {exc}") from exc

        target = Path(destination)
        if not target.is_absolute() or target.name in {"", ".", ".."}:
            raise ReleaseAssemblyError("Destination must be an absolute path with a final directory name")
        parent = target.parent
        if not parent.is_dir() or parent.is_symlink():
            raise ReleaseAssemblyError("Destination parent must be an existing real directory")
        if target.exists() or target.is_symlink():
            raise ReleaseAssemblyError("Release destination already exists")

        staging = Path(tempfile.mkdtemp(prefix=".ilan-release-", dir=str(parent)))
        try:
            written_paths = []
            for record in artifact_records:
                written_paths.append(
                    _write_exclusive(staging, record["path"], build.artifact_contents[record["artifact_id"]])
                )
            manifest_path = _write_exclusive(staging, "manifest.json", manifest_bytes)
            signature_path = _write_exclusive(staging, "manifest.sig", signature.encode("ascii"))

            # Re-read staged files before publication; only these exact bytes are published.
            for record in artifact_records:
                staged = staging.joinpath(*_safe_parts(record["path"]))
                if staged.is_symlink() or not stat.S_ISREG(staged.lstat().st_mode):
                    raise ReleaseAssemblyError("Staged artifact is not a regular file")
                actual = hashlib.sha256(staged.read_bytes()).hexdigest()
                if actual != record["sha256"]:
                    raise ReleaseAssemblyError("Staged artifact hash changed before publication")

            if target.exists() or target.is_symlink():
                raise ReleaseAssemblyError("Release destination appeared during assembly")
            os.rename(staging, target)
            try:
                dir_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                # The directory rename has already committed; file data was fsynced.
                pass

            return ReleaseResult(
                release_path=target,
                manifest_path=target / "manifest.json",
                signature_path=target / "manifest.sig",
                artifact_paths=tuple(target / path.relative_to(staging) for path in written_paths),
            )
        except Exception:
            if staging.exists():
                shutil.rmtree(staging)
            raise
