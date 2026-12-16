from __future__ import annotations

import platform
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

    def as_dict(self) -> dict[str, str]:
        return {
            "implementation": self.implementation,
            "version": self.version,
            "cache_tag": self.cache_tag,
            "sys_platform": self.sys_platform,
            "machine": self.machine,
            "soabi": self.soabi,
        }


@dataclass(frozen=True)
class RuntimeIdentityVerification:
    runtime_id: str
    environment_id: str
    identity: PythonRuntimeIdentity


def _current_python_identity() -> PythonRuntimeIdentity:
    implementation = platform.python_implementation()
    cache_tag = sys.implementation.cache_tag
    soabi = sysconfig.get_config_var("SOABI")
    machine = platform.machine()
    values = {
        "implementation": implementation,
        "version": platform.python_version(),
        "cache_tag": cache_tag,
        "sys_platform": sys.platform,
        "machine": machine,
        "soabi": soabi,
    }
    missing = [key for key, value in values.items() if not isinstance(value, str) or not value]
    if missing:
        raise RuntimeIdentityError({
            key: ("non-empty runtime identity value", repr(values[key]))
            for key in missing
        })
    return PythonRuntimeIdentity(**values)


class RuntimeIdentityVerifier:
    """Fail-closed comparison of the active interpreter to signed Manifest v2 identity."""

    def verify(self, manifest: dict[str, Any]) -> RuntimeIdentityVerification:
        validate_manifest_v2(manifest)
        runtime = manifest["python_runtime"]
        expected = runtime["identity"]
        observed = _current_python_identity()
        actual = observed.as_dict()
        mismatches = {
            field: (expected[field], actual[field])
            for field in (
                "implementation",
                "version",
                "cache_tag",
                "sys_platform",
                "machine",
                "soabi",
            )
            if expected[field] != actual[field]
        }
        if mismatches:
            raise RuntimeIdentityError(mismatches)
        return RuntimeIdentityVerification(
            runtime_id=runtime["runtime_id"],
            environment_id=runtime["environment_id"],
            identity=observed,
        )
