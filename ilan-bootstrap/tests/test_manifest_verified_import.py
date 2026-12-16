from __future__ import annotations

import importlib
import sys
import uuid
from importlib.abc import MetaPathFinder

import pytest

from manifest_core.activation_gate import VerifiedRuntimeBundle
from manifest_core.verified_import import (
    VerifiedModuleFinder, VerifiedModuleLoadError,
)


def make_bundle(prefix=None):
    root = prefix or ("_ilan_verified_" + uuid.uuid4().hex)
    return VerifiedRuntimeBundle(
        build_id="finder-test",
        runtime_id="runtime-test",
        environment_id="environment-test",
        artifacts={
            "root": b"VALUE = 41\n",
            "package": b"from .child import VALUE as CHILD_VALUE\nVALUE = CHILD_VALUE + 1\n",
            "child": b"VALUE = 41\n",
            "broken": b"raise RuntimeError('execution failed')\n",
        },
        module_artifacts={
            root: "root",
            root + ".pkg": "package",
            root + ".pkg.child": "child",
            root + ".broken": "broken",
        },
        resource_artifacts={},
        package_names=frozenset({root, root + ".pkg"}),
    ), root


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
    assert module.__file__ == f"verified://finder-test/root"
    assert module.__spec__.origin == module.__file__
    assert module.__cached__ is None


def test_package_relative_import_uses_verified_child(installed_finder):
    _, root = installed_finder
    package = importlib.import_module(root + ".pkg")
    assert package.VALUE == 42
    assert package.__path__ == []
    assert importlib.import_module(root + ".pkg.child").VALUE == 41


def test_undeclared_name_in_reserved_namespace_never_falls_through(installed_finder):
    finder, root = installed_finder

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
    invalid = VerifiedRuntimeBundle(
        build_id=bundle.build_id,
        runtime_id=bundle.runtime_id,
        environment_id=bundle.environment_id,
        artifacts=bundle.artifacts,
        module_artifacts={root + ".missing.child": "child"},
        resource_artifacts={},
        package_names=frozenset(),
    )
    with pytest.raises(ValueError, match="Parent"):
        VerifiedModuleFinder(invalid)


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
