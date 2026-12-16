from __future__ import annotations

import hashlib
import importlib.abc
import importlib.machinery
import os
import re
import stat
import sys
import sysconfig
from types import ModuleType

from .activation_gate import RuntimeActivationError, VerifiedRuntimeBundle, _BUNDLE_AUTHORITY
from .verified_import import VerifiedModuleFinder
from .inventory_scanner import _open_absolute_directory, _validate_parts


_MISSING = object()
_TOP_LEVEL = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class ImportPolicyError(ImportError):
    """Raised when an import is not authorized by the verified Runtime policy."""


class _VerifiedExternalSourceLoader(importlib.abc.Loader):
    """Executes external pure-Python modules from bytes hash-checked at resolution."""

    def __init__(self, source: bytes, origin: str, display_origin: str):
        self._source = source
        self._origin = origin
        self._display_origin = display_origin

    def create_module(self, spec):
        return None

    def exec_module(self, module: ModuleType) -> None:
        module.__file__ = self._display_origin
        module.__cached__ = None
        code = compile(self._source, self._display_origin, "exec", dont_inherit=True)
        exec(code, module.__dict__)


class VerifiedImportPolicyFinder(importlib.abc.MetaPathFinder):
    """Fail-closed import policy for Ilan, stdlib, and verified external distributions.

    Ilan imports are handed only to the paired VerifiedModuleFinder. Standard-library
    imports are resolved only beneath the active interpreter's stdlib roots. External
    imports are restricted to RECORD-owned, Inventory-hashed pure-Python source files.
    """

    def __init__(self, bundle: VerifiedRuntimeBundle, module_finder: VerifiedModuleFinder):
        if not isinstance(bundle, VerifiedRuntimeBundle) or bundle._authority is not _BUNDLE_AUTHORITY:
            raise TypeError("A Gate-issued VerifiedRuntimeBundle is required")
        if not isinstance(module_finder, VerifiedModuleFinder):
            raise TypeError("VerifiedModuleFinder is required")
        if module_finder._bundle is not bundle:
            raise ValueError("Import policy and Ilan Finder must share the same Bundle")

        if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
            raise ImportPolicyError("Secure Import Policy requires POSIX O_NOFOLLOW")
        self._bundle = bundle
        self._module_finder = module_finder
        self._ilan_roots = module_finder.reserved_namespaces
        self._stdlib = frozenset(bundle.stdlib_allowlist)
        self._external = dict(bundle.external_import_owners)
        self._stdlib_roots = self._resolve_stdlib_roots()
        self._stdlib_search_paths = self._resolve_stdlib_search_paths(self._stdlib_roots)
        known_stdlib = set(getattr(sys, "stdlib_module_names", ())) | set(sys.builtin_module_names)
        unknown_stdlib = self._stdlib - known_stdlib
        if unknown_stdlib:
            raise ImportPolicyError(
                "Manifest allowlists unknown standard-library names: "
                + ", ".join(sorted(unknown_stdlib))
            )
        collisions = self._ilan_roots.intersection(self._stdlib | set(self._external))
        if collisions:
            raise ImportPolicyError(
                "Import source namespace collision: " + ", ".join(sorted(collisions))
            )
        stdlib_shadowing = set(self._external).intersection(known_stdlib)
        if stdlib_shadowing:
            raise ImportPolicyError(
                "External distributions cannot shadow interpreter standard-library names: "
                + ", ".join(sorted(stdlib_shadowing))
            )
        for name in self._external:
            if not isinstance(name, str) or not _TOP_LEVEL.fullmatch(name):
                raise ImportPolicyError(f"Invalid external import name: {name!r}")
        self._installed = False

    @staticmethod
    def _resolve_stdlib_roots() -> tuple[str, ...]:
        paths = sysconfig.get_paths()
        roots = []
        for key in ("stdlib", "platstdlib"):
            value = paths.get(key)
            if value and os.path.isabs(value):
                real = os.path.realpath(value)
                if real not in roots:
                    roots.append(real)
        if not roots:
            raise ImportPolicyError("Cannot determine trusted interpreter standard-library roots")
        return tuple(roots)

    @staticmethod
    def _resolve_stdlib_search_paths(roots: tuple[str, ...]) -> tuple[str, ...]:
        paths = list(roots)
        shared = sysconfig.get_config_var("DESTSHARED")
        if isinstance(shared, str) and os.path.isabs(shared):
            real = os.path.realpath(shared)
            if VerifiedImportPolicyFinder._is_within(real, roots) and real not in paths:
                paths.append(real)
        return tuple(paths)

    @staticmethod
    def _is_within(path: str, roots: tuple[str, ...]) -> bool:
        real = os.path.realpath(path)
        for root in roots:
            try:
                if os.path.commonpath((real, root)) == root:
                    return True
            except ValueError:
                continue
        return False

    @property
    def installed(self) -> bool:
        return self._installed and self in sys.meta_path

    def check_conflicts(self) -> None:
        if not self._module_finder.installed:
            raise ImportPolicyError("VerifiedModuleFinder must be installed before Import Policy")
        if self._module_finder not in sys.meta_path:
            raise ImportPolicyError("VerifiedModuleFinder is not present in sys.meta_path")
        baseline = self._bundle.bootstrap_modules
        missing_or_replaced = sorted(
            name for name, module in baseline.items()
            if sys.modules.get(name, _MISSING) is not module
        )
        if missing_or_replaced:
            raise ImportPolicyError(
                "Bootstrap baseline module identity changed before policy installation: "
                + ", ".join(missing_or_replaced[:10])
            )
        known_stdlib = set(getattr(sys, "stdlib_module_names", ())) | set(sys.builtin_module_names)
        preloaded_protected = sorted(
            name for name in baseline
            if name.split(".", 1)[0] in self._ilan_roots
            or name.split(".", 1)[0] in self._external
        )
        if preloaded_protected:
            raise ImportPolicyError(
                "Ilan and external modules must not be loaded before Import Policy: "
                + ", ".join(preloaded_protected[:10])
            )
        unexpected = sorted(
            name for name in tuple(sys.modules)
            if isinstance(name, str) and name not in baseline
        )
        if unexpected:
            raise ImportPolicyError(
                "Controlled import namespace was loaded after Gate issuance but before policy installation: "
                + ", ".join(unexpected[:10])
            )
        if self in sys.meta_path:
            return

    def install(self) -> "VerifiedImportPolicyFinder":
        if self._installed and self in sys.meta_path:
            return self
        self.check_conflicts()
        sys.meta_path.insert(0, self)
        self._installed = True
        return self

    def uninstall(self) -> None:
        if self._module_finder.installed:
            raise ImportPolicyError(
                "Uninstall VerifiedModuleFinder first; Import Policy must remain active until then"
            )
        while self in sys.meta_path:
            sys.meta_path.remove(self)
        self._installed = False

    def _find_stdlib(self, fullname: str, path=None, target=None):
        for finder in (importlib.machinery.BuiltinImporter, importlib.machinery.FrozenImporter):
            spec = finder.find_spec(fullname, path, target)
            if spec is not None:
                return spec
        spec = importlib.machinery.PathFinder.find_spec(fullname, path if path is not None else self._stdlib_search_paths, target)
        if spec is None:
            raise ModuleNotFoundError(
                f"Allowlisted standard-library module {fullname!r} was not found",
                name=fullname,
            )
        if spec.origin is None:
            raise ImportPolicyError(f"Namespace packages are not permitted: {fullname}")
        if not self._is_within(spec.origin, self._stdlib_roots):
            raise ImportPolicyError(
                f"Standard-library module resolved outside trusted interpreter roots: {fullname}"
            )
        return spec

    MAX_SOURCE_BYTES = 16 * 1024 * 1024

    def _read_external_source(self, relative: str, fullname: str) -> bytes:
        root_fd, _ = _open_absolute_directory(self._bundle.environment_prefix)
        directory_fd = root_fd
        try:
            parts = _validate_parts(relative)
            for part in parts[:-1]:
                next_fd = os.open(
                    part,
                    os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
                    dir_fd=directory_fd,
                )
                if directory_fd != root_fd:
                    os.close(directory_fd)
                directory_fd = next_fd
            source_fd = os.open(
                parts[-1],
                os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
                dir_fd=directory_fd,
            )
            try:
                info = os.fstat(source_fd)
                if not stat.S_ISREG(info.st_mode):
                    raise ImportPolicyError(f"External module is not a regular file: {fullname}")
                if info.st_size > self.MAX_SOURCE_BYTES:
                    raise ImportPolicyError(f"External source exceeds size limit: {fullname}")
                with os.fdopen(source_fd, "rb", closefd=False) as stream:
                    return stream.read(self.MAX_SOURCE_BYTES + 1)
            finally:
                os.close(source_fd)
        except OSError as exc:
            raise ImportPolicyError(f"Cannot securely read external module {fullname}: {exc}") from exc
        finally:
            if directory_fd != root_fd:
                os.close(directory_fd)
            os.close(root_fd)

    def _find_external(self, fullname: str, path=None, target=None):
        dependency_id = self._external[fullname.split(".", 1)[0]]
        spec = importlib.machinery.PathFinder.find_spec(fullname, path if path is not None else self._bundle.external_search_paths, target)
        if spec is None:
            raise ModuleNotFoundError(
                f"Declared external import {fullname!r} was not found",
                name=fullname,
            )
        if spec.origin is None or spec.submodule_search_locations is not None and spec.origin is None:
            raise ImportPolicyError(f"External namespace packages are not permitted: {fullname}")
        origin = os.path.realpath(spec.origin)
        if not self._bundle.external_search_paths or not self._is_within(origin, self._bundle.external_search_paths):
            raise ImportPolicyError(
                f"External module resolved outside the verified Environment: {fullname}"
            )
        relative = os.path.relpath(origin, self._bundle.environment_prefix).replace(os.sep, "/")
        expected = self._bundle.external_file_hashes.get(relative)
        if expected is None or expected[0] != dependency_id:
            raise ImportPolicyError(
                f"External module is not owned by its declared Distribution: {fullname}"
            )
        if not relative.endswith(".py"):
            raise ImportPolicyError(
                f"Only pure-Python external modules are supported by this policy: {fullname}"
            )
        try:
            raw_origin = os.path.abspath(spec.origin)
            if raw_origin != origin:
                raise ImportPolicyError(f"External module path contains a symlink: {fullname}")
            source = self._read_external_source(relative, fullname)
        except OSError as exc:
            raise ImportPolicyError(f"Cannot securely read external module {fullname}: {exc}") from exc
        if len(source) > self.MAX_SOURCE_BYTES:
            raise ImportPolicyError(f"External source exceeds size limit: {fullname}")
        actual_hash = hashlib.sha256(source).hexdigest()
        if actual_hash != expected[1]:
            raise ImportPolicyError(
                f"External module bytes changed after Preflight: {fullname}"
            )
        is_package = spec.submodule_search_locations is not None
        display_origin = f"verified-external://{dependency_id}/{relative}"
        loader = _VerifiedExternalSourceLoader(source, origin, display_origin)
        verified_spec = importlib.machinery.ModuleSpec(
            fullname, loader, origin=display_origin, is_package=is_package
        )
        if is_package:
            verified_spec.submodule_search_locations = list(spec.submodule_search_locations)
        return verified_spec

    def find_spec(self, fullname: str, path=None, target=None):
        root = fullname.split(".", 1)[0]
        if root in self._ilan_roots:
            if not self._module_finder.installed:
                raise ImportPolicyError(
                    "VerifiedModuleFinder is not installed for the reserved Ilan namespace"
                )
            return self._module_finder.find_spec(fullname, path, target)
        if root in self._stdlib:
            return self._find_stdlib(fullname, path, target)
        if root in self._external:
            return self._find_external(fullname, path, target)
        raise ModuleNotFoundError(
            f"Import {fullname!r} is not authorized by the verified Runtime policy",
            name=fullname,
        )
