from __future__ import annotations

import importlib
import sys
import uuid
from dataclasses import replace
from importlib.abc import MetaPathFinder
from types import SimpleNamespace

import pytest

from manifest_core.activation_gate import (
    RuntimeActivationError, RuntimeActivationGate, VerifiedRuntimeBundle,
)
from manifest_core.distribution_ownership import DistributionOwnershipResult
from manifest_core.inventory_scanner import InventoryScanResult
from manifest_core.preflight import PythonRuntimePreflightResult
from manifest_core.release_verifier_v2 import VerifiedReleaseV2
from manifest_core.runtime_identity import (
    PythonRuntimeIdentity, RuntimeIdentityVerification,
)
from manifest_core.verified_import import (
    VerifiedModuleFinder, VerifiedModuleLoadError,
)


def make_bundle(prefix=None):
    root = prefix or ("_ilan_verified_" + uuid.uuid4().hex)
    identity = PythonRuntimeIdentity(
        implementation="CPython", version="3.10.12", cache_tag="cpython-310",
        sys_platform="linux", machine="x86_64", soabi="cpython-310-x86_64-linux-gnu",
        executable="/opt/ilan/.venv/bin/python3.10", prefix="/opt/ilan/.venv",
    )
    manifest = {
        "build_id": "finder-test",
        "python_runtime": {
            "runtime_id": "runtime-test", "environment_id": "environment-test",
            "identity": identity.as_dict(),\n            "stdlib_allowlist": ["math", "json"],\n            "external_dependencies": [],
            "modules": [
                {"module_name": root, "artifact_id": "root", "kind": "package"},
                {"module_name": root + ".pkg", "artifact_id": "package", "kind": "package"},
                {"module_name": root + ".pkg.child", "artifact_id": "child", "kind": "module"},
                {"module_name": root + ".broken", "artifact_id": "broken", "kind": "module"},
            ],
            "resources": [],
        },
    }
    release = VerifiedReleaseV2(
        release_path="/unused", manifest=manifest, inventory={},
        manifest_sha256="a" * 64, signature_sha256="b" * 64,
        artifacts={
            "root": SimpleNamespace(content=b"VALUE = 41\n"),
            "package": SimpleNamespace(content=b"from .child import VALUE as CHILD_VALUE\nVALUE = CHILD_VALUE + 1\n"),
            "child": SimpleNamespace(content=b"VALUE = 41\n"),
            "broken": SimpleNamespace(content=b"raise RuntimeError('execution failed')\n"),
        },
        files=("manifest.json", "manifest.sig"),
    )
    verification = RuntimeIdentityVerification("runtime-test", "environment-test", identity)
    scan = InventoryScanResult(
        environment_root=identity.prefix, environment_id="environment-test",
        files=(), scanned_roots=(),
    )
    ownership = DistributionOwnershipResult(environment_scan=scan, distributions=())
    preflight = PythonRuntimePreflightResult(release, verification, ownership)

    class SameIdentity:
        def verify(self, manifest):
            return verification

    bundle = RuntimeActivationGate(identity_verifier=SameIdentity()).authorize(preflight).claim()
    return bundle, root


@pytest.fixture
def installed_finder():
    bundle, root = make_bundle()
    finder = VerifiedModuleFinder(bundle).install()
    try:
        yield finder, root
    finally:
        finder.uninstall()
        for name in tuple(sys.modules):
            if name == root or name.startswith(root + "."):
                sys.modules.pop(name, None)


def test_loader_executes_exact_verified_bytes_and_sets_logical_origin(installed_finder):
    _, root = installed_finder
    module = importlib.import_module(root)
    assert module.VALUE == 41
    assert module.__file__ == "verified://finder-test/root"
    assert module.__spec__.origin == module.__file__
    assert module.__cached__ is None


def test_package_relative_import_uses_verified_child(installed_finder):
    _, root = installed_finder
    package = importlib.import_module(root + ".pkg")
    assert package.VALUE == 42
    assert package.__path__ == []
    assert importlib.import_module(root + ".pkg.child").VALUE == 41


def test_undeclared_name_in_reserved_namespace_never_falls_through(installed_finder):
    _, root = installed_finder

    class FallbackFinder(MetaPathFinder):
        called = False

        def find_spec(self, fullname, path=None, target=None):
            if fullname == root + ".not_declared":
                self.called = True
            return None

    fallback = FallbackFinder()
    sys.meta_path.append(fallback)
    try:
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(root + ".not_declared")
        assert fallback.called is False
    finally:
        sys.meta_path.remove(fallback)


def test_install_rejects_preloaded_reserved_sys_modules_name():
    bundle, root = make_bundle()
    sys.modules[root] = object()
    try:
        with pytest.raises(VerifiedModuleLoadError, match="sys.modules"):
            VerifiedModuleFinder(bundle).install()
    finally:
        sys.modules.pop(root, None)


def test_bundle_requires_declared_parent_package():
    bundle, root = make_bundle()
    invalid = replace(
        bundle,
        module_artifacts={root + ".missing.child": "child"},
        package_names=frozenset(),
    )
    with pytest.raises(ValueError, match="Parent"):
        VerifiedModuleFinder(invalid)


def test_bundle_cannot_be_forged_without_activation_gate():
    with pytest.raises(RuntimeActivationError, match="only be issued"):
        VerifiedRuntimeBundle(
            build_id="forged", runtime_id="runtime", environment_id="environment",
            artifacts={}, module_artifacts={}, resource_artifacts={},
        )


def test_failed_module_execution_is_not_left_in_sys_modules(installed_finder):
    _, root = installed_finder
    with pytest.raises(RuntimeError, match="execution failed"):
        importlib.import_module(root + ".broken")
    assert root + ".broken" not in sys.modules


def test_uninstall_removes_only_this_finder(installed_finder):
    finder, _ = installed_finder
    assert sys.meta_path[0] is finder
    finder.uninstall()
    assert finder not in sys.meta_path
    assert finder.installed is False
