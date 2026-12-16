from __future__ import annotations

from dataclasses import dataclass, field
from threading import Lock
import sys
from types import MappingProxyType
from typing import Mapping

from .distribution_ownership import DistributionOwnershipResult
from .preflight import PythonRuntimePreflightResult
from .release_verifier_v2 import VerifiedReleaseV2
from .runtime_identity import RuntimeIdentityVerification, RuntimeIdentityVerifier


class RuntimeActivationError(RuntimeError):
    """Raised when a preflight result cannot authorize verified loader inputs."""


_BUNDLE_AUTHORITY = object()


@dataclass(frozen=True)
class VerifiedRuntimeBundle:
    """Immutable loader input contract containing verified bytes only."""

    build_id: str
    runtime_id: str
    environment_id: str
    artifacts: Mapping[str, bytes]
    module_artifacts: Mapping[str, str]
    resource_artifacts: Mapping[tuple[str, str], str]
    package_names: frozenset[str] = frozenset()
    stdlib_allowlist: frozenset[str] = frozenset()
    external_import_owners: Mapping[str, str] = field(default_factory=dict)
    external_file_hashes: Mapping[str, tuple[str, str]] = field(default_factory=dict)
    environment_prefix: str = ""
    external_search_paths: tuple[str, ...] = ()
    bootstrap_modules: Mapping[str, object] = field(default_factory=dict)
    _authority: object = field(default=None, repr=False, compare=False)

    def __post_init__(self):
        if self._authority is not _BUNDLE_AUTHORITY:
            raise RuntimeActivationError(
                "VerifiedRuntimeBundle can only be issued by RuntimeActivationGate"
            )

    def read_artifact(self, artifact_id: str) -> bytes:
        try:
            return self.artifacts[artifact_id]
        except KeyError as exc:
            raise RuntimeActivationError(f"Artifact is not verified: {artifact_id}") from exc

    def read_module(self, module_name: str) -> bytes:
        try:
            artifact_id = self.module_artifacts[module_name]
        except KeyError as exc:
            raise RuntimeActivationError(f"Module is not declared: {module_name}") from exc
        return self.read_artifact(artifact_id)

    def read_resource(self, package_name: str, relative_path: str) -> bytes:
        try:
            artifact_id = self.resource_artifacts[(package_name, relative_path)]
        except KeyError as exc:
            raise RuntimeActivationError(
                f"Resource is not declared: {package_name}/{relative_path}"
            ) from exc
        return self.read_artifact(artifact_id)


_GRANT_AUTHORITY = object()


class RuntimeActivationGrant:
    """Single-use handoff from successful Preflight to a future Finder/Loader."""

    __slots__ = ("_bundle", "_claimed", "_lock")

    def __init__(self, bundle: VerifiedRuntimeBundle, *, _authority=None):
        if _authority is not _GRANT_AUTHORITY:
            raise RuntimeActivationError(
                "Activation grants can only be issued by RuntimeActivationGate"
            )
        self._bundle = bundle
        self._claimed = False
        self._lock = Lock()

    def claim(self) -> VerifiedRuntimeBundle:
        with self._lock:
            if self._claimed:
                raise RuntimeActivationError("Runtime activation grant has already been consumed")
            self._claimed = True
            return self._bundle


class RuntimeActivationGate:
    """Create a one-use verified-byte handoff; never installs or runs a Loader."""

    def __init__(self, identity_verifier: RuntimeIdentityVerifier | None = None):
        self._identity_verifier = identity_verifier or RuntimeIdentityVerifier()

    def authorize(self, preflight: PythonRuntimePreflightResult) -> RuntimeActivationGrant:
        if not isinstance(preflight, PythonRuntimePreflightResult):
            raise RuntimeActivationError("A genuine PythonRuntimePreflightResult is required")
        release = preflight.verified_release
        if not isinstance(release, VerifiedReleaseV2):
            raise RuntimeActivationError("Preflight does not contain a VerifiedReleaseV2")
        if not isinstance(preflight.runtime_identity, RuntimeIdentityVerification):
            raise RuntimeActivationError("Preflight Runtime Identity evidence is invalid")
        if not isinstance(preflight.distribution_ownership, DistributionOwnershipResult):
            raise RuntimeActivationError("Preflight Distribution Ownership evidence is invalid")

        try:
            current_identity = self._identity_verifier.verify(release.manifest)
        except Exception as exc:
            raise RuntimeActivationError(f"Runtime identity changed after Preflight: {exc}") from exc
        if current_identity != preflight.runtime_identity:
            raise RuntimeActivationError("Runtime identity evidence changed after Preflight")

        runtime = release.manifest["python_runtime"]
        if (
            preflight.runtime_identity.runtime_id != runtime["runtime_id"]
            or preflight.runtime_identity.environment_id != runtime["environment_id"]
        ):
            raise RuntimeActivationError(
                "Preflight Runtime/Environment identity does not match Manifest"
            )
        scan = preflight.inventory_scan
        if (
            scan.environment_root != preflight.runtime_identity.identity.prefix
            or scan.environment_id != runtime["environment_id"]
        ):
            raise RuntimeActivationError(
                "Preflight scan is not bound to the verified Python prefix"
            )

        artifacts = {
            artifact_id: bytes(artifact.content)
            for artifact_id, artifact in release.artifacts.items()
        }
        modules = {item["module_name"]: item["artifact_id"] for item in runtime["modules"]}
        resources = {
            (item["package_name"], item["relative_path"]): item["artifact_id"]
            for item in runtime["resources"]
        }
        bundle = VerifiedRuntimeBundle(
            build_id=release.manifest["build_id"],
            runtime_id=runtime["runtime_id"],
            environment_id=runtime["environment_id"],
            artifacts=MappingProxyType(artifacts),
            module_artifacts=MappingProxyType(modules),
            resource_artifacts=MappingProxyType(resources),
            package_names=frozenset(
                item["module_name"] for item in runtime["modules"]
                if item["kind"] == "package"
            ),
            stdlib_allowlist=frozenset(runtime["stdlib_allowlist"]),
            external_import_owners=MappingProxyType({
                import_name: item["dependency_id"]
                for item in runtime["external_dependencies"]
                for import_name in item["import_names"]
            }),
            external_file_hashes=MappingProxyType({
                item.path: (item.distribution_id, item.sha256)
                for item in preflight.inventory_scan.files
            }),
            environment_prefix=preflight.runtime_identity.identity.prefix,
            external_search_paths=tuple(
                preflight.runtime_identity.identity.prefix.rstrip("/") + "/" + root
                for root in preflight.inventory_scan.scanned_roots
            ),
            bootstrap_modules=MappingProxyType(dict(sys.modules)),
            _authority=_BUNDLE_AUTHORITY,
        )
        return RuntimeActivationGrant(bundle, _authority=_GRANT_AUTHORITY)
