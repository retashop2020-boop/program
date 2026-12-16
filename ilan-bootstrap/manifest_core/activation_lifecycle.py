from __future__ import annotations

import sys
import sysconfig
import threading

# Resolve lazy interpreter configuration before Gate snapshots sys.modules.
_BOOTSTRAP_CONFIG_VARS = sysconfig.get_config_vars()
_BOOTSTRAP_STDLIB_PATHS = sysconfig.get_paths()
from typing import Optional

from .activation_gate import RuntimeActivationGrant, VerifiedRuntimeBundle
from .import_policy import VerifiedImportPolicyFinder
from .verified_import import VerifiedModuleFinder


class RuntimeActivationLifecycleError(RuntimeError):
    """Raised when the verified Runtime lifecycle cannot safely transition."""


class RuntimeActivationLifecycle:
    """Coordinates the one-use Gate grant, verified Finder, and import Policy.

    Call install() during single-threaded bootstrap, before worker threads start.
    The lifecycle checks this precondition before consuming the one-use grant.
    Import this module before Gate authorization so lazy stdlib configuration
    is already present in the Gate's bootstrap module snapshot.
    """

    NEW = "NEW"
    PREPARED = "PREPARED"
    FINDER_INSTALLED = "FINDER_INSTALLED"
    ACTIVE = "ACTIVE"
    STOPPING = "STOPPING"
    CLOSED = "CLOSED"
    FAILED_CLOSED = "FAILED_CLOSED"

    def __init__(self, grant: RuntimeActivationGrant):
        if not isinstance(grant, RuntimeActivationGrant):
            raise TypeError("A Gate-issued RuntimeActivationGrant is required")
        self._grant = grant
        self._bundle: Optional[VerifiedRuntimeBundle] = None
        self._finder: Optional[VerifiedModuleFinder] = None
        self._policy: Optional[VerifiedImportPolicyFinder] = None
        self._state = self.NEW

    @property
    def state(self) -> str:
        return self._state

    @property
    def bundle(self) -> Optional[VerifiedRuntimeBundle]:
        return self._bundle

    @property
    def finder(self) -> Optional[VerifiedModuleFinder]:
        return self._finder

    @property
    def policy(self) -> Optional[VerifiedImportPolicyFinder]:
        return self._policy

    @property
    def installed(self) -> bool:
        return (
            self._finder is not None
            and self._policy is not None
            and self._finder.installed
            and self._policy.installed
            and bool(sys.meta_path)
            and sys.meta_path[0] is self._policy
        )

    def _single_threaded_bootstrap(self) -> None:
        if threading.current_thread() is not threading.main_thread() or threading.active_count() != 1:
            raise RuntimeActivationLifecycleError(
                "Runtime activation requires single-threaded main-thread bootstrap"
            )

    def install(self) -> "RuntimeActivationLifecycle":
        if self._state == self.ACTIVE and self.installed:
            raise RuntimeActivationLifecycleError("Runtime lifecycle is already active")
        if self._state != self.NEW:
            raise RuntimeActivationLifecycleError(
                f"Cannot install Runtime lifecycle from state {self._state}"
            )

        self._single_threaded_bootstrap()
        self._state = self.PREPARED
        try:
            self._bundle = self._grant.claim()
            self._finder = VerifiedModuleFinder(self._bundle)
            self._policy = VerifiedImportPolicyFinder(self._bundle, self._finder)

            self._finder.install()
            if not self._finder.installed:
                raise RuntimeActivationLifecycleError("VerifiedModuleFinder installation was not observable")
            self._state = self.FINDER_INSTALLED

            self._policy.install()
            if not self._policy.installed or not sys.meta_path or sys.meta_path[0] is not self._policy:
                raise RuntimeActivationLifecycleError("Verified Import Policy installation was not observable")
            self._state = self.ACTIVE
            return self
        except Exception as exc:
            cleanup_errors = self._rollback_install()
            if cleanup_errors:
                self._state = self.FAILED_CLOSED
                details = "; ".join(str(item) for item in cleanup_errors)
                raise RuntimeActivationLifecycleError(
                    f"Runtime activation failed and rollback was incomplete: {details}"
                ) from exc
            self._state = self.CLOSED
            raise RuntimeActivationLifecycleError(
                f"Runtime activation failed; rollback completed: {exc}"
            ) from exc

    def _rollback_install(self) -> list[Exception]:
        errors = []
        # Keep Policy installed while its paired Finder is removed.
        if self._finder is not None:
            try:
                self._finder.uninstall()
            except Exception as exc:
                errors.append(exc)
        if self._policy is not None and (self._finder is None or not self._finder.installed):
            try:
                self._policy.uninstall()
            except Exception as exc:
                errors.append(exc)

        # A non-raising uninstall is not proof that the hook was removed.
        finder_present = self._finder is not None and self._finder in sys.meta_path
        policy_present = self._policy is not None and self._policy in sys.meta_path
        if finder_present:
            errors.append(RuntimeActivationLifecycleError(
                "VerifiedModuleFinder remains installed after rollback"
            ))
        if policy_present:
            errors.append(RuntimeActivationLifecycleError(
                "VerifiedImportPolicyFinder remains installed after rollback"
            ))
        return errors

    def close(self) -> None:
        if self._state == self.CLOSED:
            return
        if self._state not in (self.ACTIVE, self.FINDER_INSTALLED, self.FAILED_CLOSED):
            raise RuntimeActivationLifecycleError(
                f"Cannot close Runtime lifecycle from state {self._state}"
            )

        self._state = self.STOPPING
        errors = []
        if self._finder is not None:
            try:
                self._finder.uninstall()
            except Exception as exc:
                errors.append(exc)

        if self._policy is not None and (self._finder is None or not self._finder.installed):
            try:
                self._policy.uninstall()
            except Exception as exc:
                errors.append(exc)

        finder_present = self._finder is not None and self._finder in sys.meta_path
        policy_present = self._policy is not None and self._policy in sys.meta_path
        if errors or finder_present or policy_present:
            self._state = self.FAILED_CLOSED
            detail = "; ".join(str(item) for item in errors) or "an activation hook remains installed"
            raise RuntimeActivationLifecycleError(
                f"Runtime lifecycle cleanup incomplete; remaining hooks are retained: {detail}"
            )

        self._state = self.CLOSED
