from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass
from os import PathLike
from typing import Any

from .validation_v2 import validate_manifest_and_inventory_v2


class InventoryScanError(ValueError):
    """Raised when a live Python environment differs from its signed Inventory."""


def _is_unrecorded_bytecode_cache(path: str) -> bool:
    return path.endswith(".pyc") and "/__pycache__/" in f"/{path}/"


@dataclass(frozen=True)
class ScannedFile:
    path: str
    sha256: str
    size: int
    distribution_id: str


@dataclass(frozen=True)
class InventoryScanResult:
    environment_root: str
    environment_id: str
    files: tuple[ScannedFile, ...]
    scanned_roots: tuple[str, ...]


class PythonInventoryScanner:
    """Compare a live POSIX environment to an already verified Inventory.

    Inventory ownership labels are treated as signed claims. This scanner proves
    path-set and byte integrity, but does not independently prove wheel RECORD
    ownership; that requires a separate distribution-metadata verifier.
    """

    def scan(
        self,
        environment_root: str | PathLike[str],
        inventory: dict[str, Any],
        manifest: dict[str, Any],
    ) -> InventoryScanResult:
        if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
            raise InventoryScanError("Secure Inventory scan requires POSIX O_NOFOLLOW")
        try:
            validate_manifest_and_inventory_v2(manifest, inventory)
            root_fd, normalized_root = _open_absolute_directory(environment_root)
            try:
                expected = {item["path"]: item for item in inventory["files"]}
                observed: dict[str, ScannedFile] = {}
                roots = tuple(inventory["scan_roots"])
                for scan_root in roots:
                    root_dir_fd = _open_directory_beneath(root_fd, scan_root)
                    try:
                        for relative_path, file_fd in _walk_files(root_dir_fd, scan_root):
                            try:
                                info = os.fstat(file_fd)
                                if not stat.S_ISREG(info.st_mode):
                                    raise InventoryScanError(
                                        f"Non-regular file in scan root: {relative_path}"
                                    )
                                record = expected.get(relative_path)
                                if record is None and _is_unrecorded_bytecode_cache(relative_path):
                                    # Unrecorded bytecode caches are mutable,
                                    # interpreter-generated files, not release inputs.
                                    continue
                                if record is None:
                                    raise InventoryScanError(
                                        f"Unlisted file found in Environment: {relative_path}"
                                    )
                                digest, size = _hash_fd(file_fd)
                                if digest != record["sha256"]:
                                    raise InventoryScanError(
                                        f"File hash mismatch: {relative_path}"
                                    )
                                observed[relative_path] = ScannedFile(
                                    path=relative_path,
                                    sha256=digest,
                                    size=size,
                                    distribution_id=record["distribution_id"],
                                )
                            finally:
                                os.close(file_fd)
                    finally:
                        os.close(root_dir_fd)

                # Inventory entries outside directory Scan Roots are exact,
                # individually opened files. They are never recursively enumerated.
                external_paths = sorted(
                    path for path in set(expected) - set(observed)
                    if not any(path.startswith(root.rstrip("/") + "/") for root in roots)
                )
                for relative_path in external_paths:
                    file_fd = _open_regular_file_beneath(root_fd, relative_path)
                    try:
                        record = expected[relative_path]
                        digest, size = _hash_fd(file_fd)
                        if digest != record["sha256"]:
                            raise InventoryScanError(f"File hash mismatch: {relative_path}")
                        observed[relative_path] = ScannedFile(
                            path=relative_path,
                            sha256=digest,
                            size=size,
                            distribution_id=record["distribution_id"],
                        )
                    finally:
                        os.close(file_fd)

                missing = sorted(set(expected) - set(observed))
                if missing:
                    raise InventoryScanError(f"Inventory files are missing: {missing}")
                return InventoryScanResult(
                    environment_root=normalized_root,
                    environment_id=inventory["environment_id"],
                    files=tuple(observed[path] for path in sorted(observed)),
                    scanned_roots=roots,
                )
            finally:
                os.close(root_fd)
        except InventoryScanError:
            raise
        except Exception as exc:
            raise InventoryScanError(f"Python Environment Inventory scan failed: {exc}") from exc


def _validate_parts(value: str) -> tuple[str, ...]:
    if (
        not isinstance(value, str)
        or not value
        or value.startswith("/")
        or "\\" in value
        or ":" in value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise InventoryScanError(f"Unsafe relative POSIX path: {value!r}")
    parts = tuple(value.split("/"))
    if any(part in {"", ".", ".."} for part in parts):
        raise InventoryScanError(f"Non-canonical relative path: {value!r}")
    return parts


def _open_absolute_directory(path: str | PathLike[str]) -> tuple[int, str]:
    raw = os.fspath(path)
    if not isinstance(raw, str) or not os.path.isabs(raw):
        raise InventoryScanError("Environment root must be an absolute path")
    normalized = os.path.normpath(raw)
    if normalized != raw:
        raise InventoryScanError("Environment root must be normalized")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    fd = os.open("/", flags)
    try:
        for part in raw.split("/")[1:]:
            if not part:
                continue
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd, normalized
    except OSError as exc:
        os.close(fd)
        raise InventoryScanError(f"Cannot securely open Environment root: {exc}") from exc


def _open_directory_beneath(root_fd: int, relative_path: str) -> int:
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    fd = os.dup(root_fd)
    try:
        for part in _validate_parts(relative_path):
            next_fd = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except OSError as exc:
        os.close(fd)
        raise InventoryScanError(
            f"Cannot securely open Scan Root {relative_path!r}: {exc}"
        ) from exc


def _open_regular_file_beneath(root_fd: int, relative_path: str) -> int:
    """Open one exact regular file beneath root without following any symlink."""
    parts = _validate_parts(relative_path)
    directory_fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            next_fd = os.open(
                part,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
                dir_fd=directory_fd,
            )
            os.close(directory_fd)
            directory_fd = next_fd
        before = os.stat(parts[-1], dir_fd=directory_fd, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode):
            raise InventoryScanError(f"Not a regular file: {relative_path}")
        fd = os.open(
            parts[-1],
            os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
            | getattr(os, "O_NONBLOCK", 0),
            dir_fd=directory_fd,
        )
        after = os.fstat(fd)
        if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
            os.close(fd)
            raise InventoryScanError(f"File changed while opening: {relative_path}")
        if not stat.S_ISREG(after.st_mode):
            os.close(fd)
            raise InventoryScanError(f"Not a regular file: {relative_path}")
        return fd
    except OSError as exc:
        raise InventoryScanError(
            f"Cannot securely open exact Inventory file {relative_path!r}: {exc}"
        ) from exc
    finally:
        os.close(directory_fd)


def _walk_files(directory_fd: int, prefix: str):
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
    for name in sorted(os.listdir(directory_fd)):
        if name in {"", ".", ".."} or "/" in name or "\\" in name or "\x00" in name:
            raise InventoryScanError("Invalid filesystem entry name")
        relative_path = f"{prefix}/{name}"
        try:
            before = os.stat(name, dir_fd=directory_fd, follow_symlinks=False)
        except OSError as exc:
            raise InventoryScanError(f"Cannot inspect {relative_path}: {exc}") from exc
        if stat.S_ISLNK(before.st_mode):
            raise InventoryScanError(f"Symlink found: {relative_path}")
        if stat.S_ISDIR(before.st_mode):
            try:
                child_fd = os.open(name, flags, dir_fd=directory_fd)
            except OSError as exc:
                raise InventoryScanError(f"Cannot open directory {relative_path}: {exc}") from exc
            try:
                after = os.fstat(child_fd)
                if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
                    raise InventoryScanError(f"Directory changed during scan: {relative_path}")
                yield from _walk_files(child_fd, relative_path)
            finally:
                os.close(child_fd)
        elif stat.S_ISREG(before.st_mode):
            try:
                file_fd = os.open(
                    name,
                    os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
                    | getattr(os, "O_NONBLOCK", 0),
                    dir_fd=directory_fd,
                )
            except OSError as exc:
                raise InventoryScanError(f"Cannot open file {relative_path}: {exc}") from exc
            after = os.fstat(file_fd)
            if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
                os.close(file_fd)
                raise InventoryScanError(f"File changed during scan: {relative_path}")
            yield relative_path, file_fd
        else:
            raise InventoryScanError(f"Non-regular filesystem entry: {relative_path}")


def _hash_fd(fd: int) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while True:
        chunk = os.read(fd, 1024 * 1024)
        if not chunk:
            break
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size
