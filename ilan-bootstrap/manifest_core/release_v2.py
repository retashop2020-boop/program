from __future__ import annotations

import base64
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

from .build_v2 import BuildResultV2
from .canonical import canonical_json
from .release import _safe_parts, _write_exclusive
from .release_verifier_v2 import ReleaseVerifierV2


class ReleaseV2AssemblyError(ValueError):
    """Raised when a Manifest v2 Release cannot be safely assembled."""


@dataclass(frozen=True)
class ReleaseV2Result:
    release_path: Path
    manifest_path: Path
    signature_path: Path
    artifact_paths: tuple[Path, ...]


class ReleaseV2Assembler:
    """Sign, stage, independently verify, and atomically publish a v2 Release."""

    def assemble(
        self,
        build: BuildResultV2,
        destination: str | os.PathLike[str],
        private_key: Ed25519PrivateKey,
        trusted_keys: dict[str, Any] | bytes | str,
        *,
        now: datetime | None = None,
    ) -> ReleaseV2Result:
        if not isinstance(build, BuildResultV2):
            raise ReleaseV2AssemblyError("build must be a BuildResultV2")
        if not isinstance(private_key, Ed25519PrivateKey):
            raise ReleaseV2AssemblyError("An Ed25519 private key is required")
        try:
            manifest_bytes = canonical_json(build.manifest)
            if manifest_bytes != build.manifest_bytes:
                raise ReleaseV2AssemblyError("Manifest bytes do not match the Manifest object")
            if canonical_json(build.inventory) != build.inventory_bytes:
                raise ReleaseV2AssemblyError("Inventory bytes do not match the Inventory object")
        except (TypeError, ValueError) as exc:
            if isinstance(exc, ReleaseV2AssemblyError):
                raise
            raise ReleaseV2AssemblyError(f"Build result is not canonical: {exc}") from exc

        records = build.manifest.get("artifacts", [])
        expected_ids = {item["artifact_id"] for item in records}
        if len(expected_ids) != len(records) or set(build.artifact_contents) != expected_ids:
            raise ReleaseV2AssemblyError("Artifact content set does not match Manifest")
        for record in records:
            content = build.artifact_contents[record["artifact_id"]]
            if not isinstance(content, bytes):
                raise ReleaseV2AssemblyError("Artifact content must be immutable bytes")
            if hashlib.sha256(content).hexdigest() != record["sha256"]:
                raise ReleaseV2AssemblyError(f"Artifact hash mismatch: {record['artifact_id']}")
            _safe_parts(record["path"])
        if any(item["path"] in {"manifest.json", "manifest.sig"} for item in records):
            raise ReleaseV2AssemblyError("Artifact path collides with reserved control files")

        try:
            signature = base64.b64encode(private_key.sign(manifest_bytes))
            signature_text = signature.decode("ascii")
        except Exception as exc:
            raise ReleaseV2AssemblyError(f"Could not sign Manifest v2: {exc}") from exc

        target = Path(destination)
        if not target.is_absolute() or target.name in {"", ".", ".."}:
            raise ReleaseV2AssemblyError("Destination must be an absolute path with a final directory name")
        parent = target.parent
        if not parent.is_dir() or parent.is_symlink():
            raise ReleaseV2AssemblyError("Destination parent must be an existing real directory")
        if target.exists() or target.is_symlink():
            raise ReleaseV2AssemblyError("Release destination already exists")

        staging = Path(tempfile.mkdtemp(prefix=".ilan-release-v2-", dir=str(parent)))
        try:
            written_paths = []
            for record in records:
                written_paths.append(
                    _write_exclusive(staging, record["path"], build.artifact_contents[record["artifact_id"]])
                )
            _write_exclusive(staging, "manifest.json", manifest_bytes)
            _write_exclusive(staging, "manifest.sig", signature_text.encode("ascii"))

            # Verify the complete staged tree, signature, trust, canonical JSON and all hashes.
            ReleaseVerifierV2().verify(staging, trusted_keys, now=now)

            for record in records:
                staged = staging.joinpath(*_safe_parts(record["path"]))
                if staged.is_symlink() or not stat.S_ISREG(staged.lstat().st_mode):
                    raise ReleaseV2AssemblyError("Staged artifact is not a regular file")
            if target.exists() or target.is_symlink():
                raise ReleaseV2AssemblyError("Release destination appeared during assembly")
            os.rename(staging, target)
            try:
                dir_fd = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
            return ReleaseV2Result(
                release_path=target,
                manifest_path=target / "manifest.json",
                signature_path=target / "manifest.sig",
                artifact_paths=tuple(target / path.relative_to(staging) for path in written_paths),
            )
        except Exception as exc:
            if staging.exists():
                shutil.rmtree(staging)
            if isinstance(exc, ReleaseV2AssemblyError):
                raise
            raise ReleaseV2AssemblyError(f"Manifest v2 Release assembly failed: {exc}") from exc
