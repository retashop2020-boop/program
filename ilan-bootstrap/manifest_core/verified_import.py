from __future__ import annotations

import importlib.abc
import importlib.machinery
import re
import sys
from threading import RLock
from types import ModuleType

from .activation_gate import (
    RuntimeActivationError, VerifiedRuntimeBundle, _BUNDLE_AUTHORITY,
)


_MODULE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")


class VerifiedModuleLoadError(ImportError):
    """Raised when a verified Ilan module cannot be resolved or executed."""


class VerifiedModuleLoader(importlib.abc.Loader):
    """Compile and execute only the exact bytes held by VerifiedRuntimeBundle."""

    def __init__(self, bundle: VerifiedRuntimeBundle):
        if not isinstance(bundle, VerifiedRuntimeBundle) or bundle._authority is not _BUNDLE_AUTHORITY:
            raise TypeError("A Gate-issued VerifiedRuntimeBundle is required")
        self._bundle = bundle

    def create_module(self, spec):
        return None

    def exec_module(self, module: ModuleType) -> None:
        name = module.__spec__.name
        try:
            source = self._bundle.read_module(name)
        except RuntimeActivationError as exc:
            raise VerifiedModuleLoadError(str(exc)) from exc
        origin = module.__spec__.origin
        try:
            code = compile(source, origin, "exec", dont_inherit=True)
        except (SyntaxError, ValueError, TypeError) as exc:
            raise VerifiedModuleLoadError(f"Verified source cannot be compiled: {name}") from exc
        module.__file__ = origin
        module.__cached__ = None
        exec(code, module.__dict__)


class VerifiedModuleFinder(importlib.abc.MetaPathFinder):
    """Owns declared Ilan namespaces and prevents ordinary-finder fallback."""

    def __init__(self, bundle: VerifiedRuntimeBundle):
        if not isinstance(bundle, VerifiedRuntimeBundle):
            raise TypeError("VerifiedRuntimeBundle is required")
        self._bundle = bundle
        self._loader = VerifiedModuleLoader(bundle)
        self._modules = frozenset(bundle.module_artifacts)
        self._packages = frozenset(bundle.package_names)
        if not self._modules:
            raise ValueError("Verified Runtime Bundle declares no Ilan modules")
        for name in self._modules:
            if not isinstance(name, str) or not _MODULE_NAME.fullmatch(name):
                raise ValueError(f"Invalid declared module name: {name!r}")
            parent = name.rpartition(".")[0]
            while parent:
                if parent not in self._modules or parent not in self._packages:
                    raise ValueError(f"Parent {parent!r} must be a declared package")
                parent = parent.rpartition(".")[0]
        if not self._packages.issubset(self._modules):
            raise ValueError("Package names must also be declared modules")
        self._roots = frozenset(name.split(".", 1)[0] for name in self._modules)
        self._lock = RLock()
        self._installed = False

    @property
    def reserved_namespaces(self) -> frozenset[str]:
        return self._roots

    @property
    def installed(self) -> bool:
        return self._installed and self in sys.meta_path

    def check_conflicts(self) -> None:
        """Reject preloaded Ilan names before the Finder is installed."""
        conflicts = sorted(
            name for name in tuple(sys.modules)
            if isinstance(name, str)
            and any(name == root or name.startswith(root + ".") for root in self._roots)
        )
        if conflicts:
            raise VerifiedModuleLoadError(
                "Preloaded sys.modules entries conflict with reserved Ilan namespaces: "
                + ", ".join(conflicts[:10])
            )
        for finder in tuple(sys.meta_path):
            if finder is self or not isinstance(finder, VerifiedModuleFinder):
                continue
            overlap = self._roots.intersection(finder.reserved_namespaces)
            if overlap:
                raise VerifiedModuleLoadError(
                    "Another VerifiedModuleFinder already reserves: " + ", ".join(sorted(overlap))
                )

    def install(self) -> "VerifiedModuleFinder":
        """Install at the front of sys.meta_path after checking reserved names."""
        with self._lock:
            if self in sys.meta_path:
                sys.meta_path.remove(self)
            self.check_conflicts()
            sys.meta_path.insert(0, self)
            self._installed = True
        return self

    def uninstall(self) -> None:
        """Remove only this Finder; never rewrites other import hooks or paths."""
        with self._lock:
            while self in sys.meta_path:
                sys.meta_path.remove(self)
            self._installed = False

    def find_spec(self, fullname: str, path=None, target=None):
        root = fullname.split(".", 1)[0]
        if root not in self._roots:
            return None
        if fullname not in self._modules:
            raise ModuleNotFoundError(
                f"{fullname!r} is inside a reserved Ilan namespace but is not declared",
                name=fullname,
            )
        is_package = fullname in self._packages
        origin = f"verified://{self._bundle.build_id}/{self._bundle.module_artifacts[fullname]}"
        spec = importlib.machinery.ModuleSpec(
            fullname, self._loader, origin=origin, is_package=is_package
        )
        if is_package:
            spec.submodule_search_locations = []
        return spec
