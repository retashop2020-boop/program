from __future__ import annotations

import importlib
import hashlib
import sys
import uuid
from dataclasses import replace
from pathlib import Path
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
from manifest_core.import_policy import ImportPolicyError, VerifiedImportPolicyFinder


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
            "identity": identity.as_dict(),
            "stdlib_allowlist": ["math", "json"],
            "external_dependencies": [],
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



def test_import_policy_allows_only_declared_standard_library():
    bundle, _ = make_bundle()
    finder = VerifiedModuleFinder(bundle)
    policy = VerifiedImportPolicyFinder(bundle, finder)
    assert policy.find_spec("math") is not None
    with pytest.raises(ModuleNotFoundError, match="not authorized"):
        policy.find_spec("subprocess")


def test_import_policy_rejects_unknown_stdlib_allowlist_name():
    bundle, _ = make_bundle()
    invalid = replace(bundle, stdlib_allowlist=frozenset({"not_a_real_stdlib_module"}))
    with pytest.raises(ImportPolicyError, match="unknown standard-library"):
        VerifiedImportPolicyFinder(invalid, VerifiedModuleFinder(invalid))


def test_external_pure_python_import_uses_inventory_hashed_bytes(tmp_path):
    bundle, _ = make_bundle()
    site = tmp_path / "site-packages"
    package = site / "demo_ext"
    package.mkdir(parents=True)
    init_path = package / "__init__.py"
    child_path = package / "child.py"
    init_bytes = b"VALUE = 73\n"
    child_bytes = b"CHILD = 19\n"
    init_path.write_bytes(init_bytes)
    child_path.write_bytes(child_bytes)
    hashes = {
        "site-packages/demo_ext/__init__.py": ("dep-demo", hashlib.sha256(init_bytes).hexdigest()),
        "site-packages/demo_ext/child.py": ("dep-demo", hashlib.sha256(child_bytes).hexdigest()),
    }
    bundle = replace(
        bundle,
        environment_prefix=str(tmp_path),
        external_search_paths=(str(site),),
        external_import_owners={"demo_ext": "dep-demo"},
        external_file_hashes=hashes,
    )
    finder = VerifiedModuleFinder(bundle).install()
    policy = VerifiedImportPolicyFinder(bundle, finder).install()
    try:
        module = importlib.import_module("demo_ext")
        child = importlib.import_module("demo_ext.child")
        assert module.VALUE == 73
        assert child.CHILD == 19
        assert module.__file__ == "verified-external://dep-demo/site-packages/demo_ext/__init__.py"
    finally:
        finder.uninstall()
        policy.uninstall()
        sys.modules.pop("demo_ext.child", None)
        sys.modules.pop("demo_ext", None)


def test_external_import_rejects_bytes_changed_after_preflight(tmp_path):
    bundle, _ = make_bundle()
    site = tmp_path / "site-packages"
    package = site / "changed_ext"
    package.mkdir(parents=True)
    source = package / "__init__.py"
    verified = b"VALUE = 1\n"
    source.write_bytes(verified)
    bundle = replace(
        bundle,
        environment_prefix=str(tmp_path),
        external_search_paths=(str(site),),
        external_import_owners={"changed_ext": "dep-changed"},
        external_file_hashes={
            "site-packages/changed_ext/__init__.py":
                ("dep-changed", hashlib.sha256(verified).hexdigest())
        },
    )
    source.write_bytes(b"VALUE = 2\n")
    finder = VerifiedModuleFinder(bundle).install()
    policy = VerifiedImportPolicyFinder(bundle, finder)
    try:
        with pytest.raises(ImportPolicyError, match="changed after Preflight"):
            policy.find_spec("changed_ext")
    finally:
        finder.uninstall()


def test_import_policy_blocks_unapproved_finder_fallback():
    bundle, _ = make_bundle()
    finder = VerifiedModuleFinder(bundle).install()
    policy = VerifiedImportPolicyFinder(bundle, finder).install()

    class FallbackFinder(MetaPathFinder):
        called = False

        def find_spec(self, fullname, path=None, target=None):
            if fullname == "unapproved_dependency":
                self.called = True
            return None

    fallback = FallbackFinder()
    sys.meta_path.append(fallback)
    try:
        with pytest.raises(ModuleNotFoundError, match="not authorized"):
            importlib.import_module("unapproved_dependency")
        assert fallback.called is False
    finally:
        sys.meta_path.remove(fallback)
        finder.uninstall()
        policy.uninstall()


def test_external_import_cannot_claim_stdlib_namespace():
    bundle, _ = make_bundle()
    invalid = replace(
        bundle,
        external_import_owners={"json": "malicious-distribution"},
    )
    with pytest.raises(ImportPolicyError, match="shadow interpreter"):
        VerifiedImportPolicyFinder(invalid, VerifiedModuleFinder(invalid))



def test_import_policy_owns_first_meta_path_slot_and_uninstalls_fail_closed():
    bundle, root = make_bundle()
    finder = VerifiedModuleFinder(bundle).install()
    policy = VerifiedImportPolicyFinder(bundle, finder).install()
    assert sys.meta_path[0] is policy
    with pytest.raises(ImportPolicyError, match="Uninstall VerifiedModuleFinder first"):
        policy.uninstall()
    finder.uninstall()
    with pytest.raises(ImportPolicyError, match="not installed"):
        policy.find_spec(root + ".missing")
    policy.uninstall()


def test_import_policy_rejects_replaced_bootstrap_module_identity():
    bundle, _ = make_bundle()
    finder = VerifiedModuleFinder(bundle).install()
    policy = VerifiedImportPolicyFinder(bundle, finder)
    import json
    original = sys.modules["json"]
    try:
        sys.modules["json"] = object()
        with pytest.raises(ImportPolicyError, match="Bootstrap baseline module identity changed"):
            policy.install()
    finally:
        sys.modules["json"] = original
        finder.uninstall()


def test_import_policy_rejects_new_stdlib_module_loaded_between_gate_and_install():
    bundle, _ = make_bundle()
    finder = VerifiedModuleFinder(bundle).install()
    policy = VerifiedImportPolicyFinder(bundle, finder)
    name = "json._ilan_bootstrap_probe"
    try:
        sys.modules[name] = object()
        with pytest.raises(ImportPolicyError, match="loaded after Gate issuance"):
            policy.install()
    finally:
        sys.modules.pop(name, None)
        finder.uninstall()


def test_import_policy_rejects_external_namespace_packages(tmp_path):
    bundle, _ = make_bundle()
    site = tmp_path / "site-packages"
    (site / "namespace_only").mkdir(parents=True)
    bundle = replace(
        bundle,
        environment_prefix=str(tmp_path),
        external_search_paths=(str(site),),
        external_import_owners={"namespace_only": "dep-ns"},
    )
    finder = VerifiedModuleFinder(bundle)
    policy = VerifiedImportPolicyFinder(bundle, finder)
    with pytest.raises(ImportPolicyError, match="External namespace packages are not permitted"):
        policy.find_spec("namespace_only")


def test_import_policy_rejects_external_binary_extensions(tmp_path):
    import importlib.machinery
    bundle, _ = make_bundle()
    site = tmp_path / "site-packages"
    package = site / "binary_only"
    package.mkdir(parents=True)
    init = package / "__init__.py"
    init_bytes = b"VALUE = 1\\n"
    init.write_bytes(init_bytes)
    suffix = importlib.machinery.EXTENSION_SUFFIXES[0]
    binary = package / ("module" + suffix)
    binary.write_bytes(b"not-a-real-extension")
    init_relative = "site-packages/binary_only/__init__.py"
    binary_relative = "site-packages/binary_only/module" + suffix
    bundle = replace(
        bundle,
        environment_prefix=str(tmp_path),
        external_search_paths=(str(site),),
        external_import_owners={"binary_only": "dep-bin"},
        external_file_hashes={
            init_relative: ("dep-bin", hashlib.sha256(init_bytes).hexdigest()),
            binary_relative: ("dep-bin", hashlib.sha256(binary.read_bytes()).hexdigest()),
        },
    )
    finder = VerifiedModuleFinder(bundle)
    policy = VerifiedImportPolicyFinder(bundle, finder)
    package_spec = policy.find_spec("binary_only")
    with pytest.raises(ImportPolicyError, match="Only pure-Python"):
        policy.find_spec("binary_only.module", package_spec.submodule_search_locations)


def test_import_policy_rejects_external_module_present_in_gate_baseline():
    name = "ilan_external_preloaded_probe"
    sys.modules[name] = object()
    try:
        bundle, _ = make_bundle()
        bundle = replace(bundle, external_import_owners={name: "dep-probe"})
        finder = VerifiedModuleFinder(bundle).install()
        policy = VerifiedImportPolicyFinder(bundle, finder)
        try:
            with pytest.raises(ImportPolicyError, match="must not be loaded before Import Policy"):
                policy.install()
        finally:
            finder.uninstall()
    finally:
        sys.modules.pop(name, None)


def test_import_policy_rejects_any_module_loaded_after_gate_issuance():
    bundle, _ = make_bundle()
    finder = VerifiedModuleFinder(bundle).install()
    policy = VerifiedImportPolicyFinder(bundle, finder)
    name = "unapproved_after_gate_probe"
    try:
        sys.modules[name] = object()
        with pytest.raises(ImportPolicyError, match="loaded after Gate issuance"):
            policy.install()
    finally:
        sys.modules.pop(name, None)
        finder.uninstall()


def test_import_policy_allows_private_stdlib_submodules_under_allowlisted_root():
    bundle, _ = make_bundle()
    finder = VerifiedModuleFinder(bundle)
    policy = VerifiedImportPolicyFinder(bundle, finder)
    package_spec = policy.find_spec("json")
    spec = policy.find_spec("json.decoder", package_spec.submodule_search_locations)
    assert spec is not None
    assert spec.origin.startswith(policy._stdlib_roots)
