from __future__ import annotations

import os
import platform
import stat
import sys
import sysconfig
from dataclasses import dataclass
from typing import Any

from .validation_v2 import validate_manifest_v2


class RuntimeIdentityError(ValueError):
    """Raised when the running Python interpreter differs from signed Runtime identity."""

    def __init__(self, mismatches: dict[str, tuple[str, str]]):
        self.mismatches = dict(mismatches)
        details = "; ".join(
            f"{field}: expected {expected!r}, observed {observed!r}"
            for field, (expected, observed) in sorted(mismatches.items())
        )
        super().__init__(f"Python Runtime identity mismatch: {details}")


@dataclass(frozen=True)
class PythonRuntimeIdentity:
    implementation: str
    version: str
    cache_tag: str
    sys_platform: str
    machine: str
    soabi: str
    executable: str
    prefix: str

    def as_dict(self) -> dict[str, str]:
        return {
            "implementation": self.implementation,
            "version": self.version,
            "cache_tag": self.cache_tag,
            "sys_platform": self.sys_platform,
            "machine": self.machine,
            "soabi": self.soabi,
            "executable": self.executable,
            "prefix": self.prefix,
        }


@dataclass(frozen=True)
class RuntimeIdentityVerification:
    runtime_id: str
    environment_id: str
    identity: PythonRuntimeIdentity


def _canonical_existing_path(value: str, *, directory: bool, label: str) -> str:
    if not isinstance(value, str) or not value or not os.path.isabs(value):
        raise RuntimeIdentityError({label: ("absolute canonical path", repr(value))})
    resolved = os.path.realpath(value)
    if not os.path.isabs(resolved) or os.path.normpath(resolved) != resolved:
        raise RuntimeIdentityError({label: ("absolute canonical path", resolved)})
    try:
        info = os.stat(resolved, follow_symlinks=False)
    except OSError as exc:
        raise RuntimeIdentityError({label: ("existing filesystem path", str(exc))}) from exc
    valid = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    if not valid:
        expected = "directory" if directory else "regular executable file"
        raise RuntimeIdentityError({label: (expected, "wrong filesystem object type")})
    if not directory and not os.access(resolved, os.X_OK):
        raise RuntimeIdentityError({label: ("executable file", "execute permission is absent")})
    return resolved


def _current_python_identity() -> PythonRuntimeIdentity:
    values = {
        "implementation": platform.python_implementation(),
        "version": platform.python_version(),
        "cache_tag": sys.implementation.cache_tag,
        "sys_platform": sys.platform,
        "machine": platform.machine(),
        "soabi": sysconfig.get_config_var("SOABI"),
    }
    missing = [key for key, value in values.items() if not isinstance(value, str) or not value]
    if missing:
        raise RuntimeIdentityError({
            key: ("non-empty runtime identity value", repr(values[key]))
            for key in missing
        })
    executable = _canonical_existing_path(sys.executable, directory=False, label="executable")
    prefix = _canonical_existing_path(sys.prefix, directory=True, label="prefix")
    return PythonRuntimeIdentity(**values, executable=executable, prefix=prefix)


class RuntimeIdentityVerifier:
    """Fail-closed comparison of interpreter ABI and canonical executable/environment paths."""

    def verify(self, manifest: dict[str, Any]) -> RuntimeIdentityVerification:
        validate_manifest_v2(manifest)
        runtime = manifest["python_runtime"]
        expected = runtime["identity"]
        observed = _current_python_identity()
        actual = observed.as_dict()
        fields = (
            "implementation", "version", "cache_tag", "sys_platform",
            "machine", "soabi", "executable", "prefix",
        )
        mismatches = {
            field: (expected[field], actual[field])
            for field in fields
            if expected[field] != actual[field]
        }
        if mismatches:
            raise RuntimeIdentityError(mismatches)
        return RuntimeIdentityVerification(
            runtime_id=runtime["runtime_id"],
            environment_id=runtime["environment_id"],
            identity=observed,
        )
