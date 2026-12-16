from __future__ import annotations

import sys

import pytest

from manifest_core import activation_gate
from manifest_core.activation_lifecycle import (
    RuntimeActivationLifecycle,
    RuntimeActivationLifecycleError,
)
from manifest_core.import_policy import VerifiedImportPolicyFinder
from manifest_core.verified_import import VerifiedModuleFinder
from test_manifest_verified_import import make_bundle


def make_grant():
    # The lifecycle module must resolve lazy sysconfig imports before Gate snapshots modules.
    if sys.platform.startswith("linux"):
        assert any(name.startswith("_sysconfigdata") for name in sys.modules)
    bundle, root = make_bundle()
    grant = activation_gate.RuntimeActivationGrant(
        bundle, _authority=activation_gate._GRANT_AUTHORITY
    )
    return grant, root


def test_lifecycle_installs_policy_before_finder_and_closes_in_safe_order():
    grant, _ = make_grant()
    lifecycle = RuntimeActivationLifecycle(grant)
    lifecycle.install()

    assert lifecycle.state == lifecycle.ACTIVE
    assert lifecycle.installed is True
    assert sys.meta_path[0] is lifecycle.policy
    assert lifecycle.finder in sys.meta_path

    order = []
    finder_uninstall = lifecycle.finder.uninstall
    policy_uninstall = lifecycle.policy.uninstall

    def uninstall_finder():
        order.append("finder")
        return finder_uninstall()

    def uninstall_policy():
        order.append("policy")
        return policy_uninstall()

    lifecycle.finder.uninstall = uninstall_finder
    lifecycle.policy.uninstall = uninstall_policy
    lifecycle.close()

    assert order == ["finder", "policy"]
    assert lifecycle.state == lifecycle.CLOSED
    assert lifecycle.finder not in sys.meta_path
    assert lifecycle.policy not in sys.meta_path


def test_lifecycle_rejects_duplicate_install():
    grant, _ = make_grant()
    lifecycle = RuntimeActivationLifecycle(grant).install()
    try:
        with pytest.raises(RuntimeActivationLifecycleError, match="already active"):
            lifecycle.install()
    finally:
        lifecycle.close()


def test_policy_install_failure_rolls_back_finder(monkeypatch):
    grant, _ = make_grant()

    def fail_install(self):
        raise RuntimeError("controlled policy failure")

    monkeypatch.setattr(VerifiedImportPolicyFinder, "install", fail_install)
    lifecycle = RuntimeActivationLifecycle(grant)
    with pytest.raises(RuntimeActivationLifecycleError, match="rollback completed"):
        lifecycle.install()

    assert lifecycle.state == lifecycle.CLOSED
    assert lifecycle.finder not in sys.meta_path
    assert lifecycle.policy not in sys.meta_path


def test_finder_install_failure_prevents_policy_install(monkeypatch):
    grant, _ = make_grant()
    calls = []

    def fail_finder(self):
        calls.append("finder")
        raise RuntimeError("controlled finder failure")

    def policy_install(self):
        calls.append("policy")
        return self

    monkeypatch.setattr(VerifiedModuleFinder, "install", fail_finder)
    monkeypatch.setattr(VerifiedImportPolicyFinder, "install", policy_install)
    lifecycle = RuntimeActivationLifecycle(grant)

    with pytest.raises(RuntimeActivationLifecycleError, match="rollback completed"):
        lifecycle.install()

    assert calls == ["finder"]
    assert lifecycle.state == lifecycle.CLOSED
    assert lifecycle.finder not in sys.meta_path


def test_cleanup_failure_retains_policy_and_reports_failed_closed(monkeypatch):
    grant, _ = make_grant()
    lifecycle = RuntimeActivationLifecycle(grant).install()
    original_uninstall = lifecycle.finder.uninstall

    def fail_uninstall():
        raise RuntimeError("controlled finder cleanup failure")

    lifecycle.finder.uninstall = fail_uninstall
    with pytest.raises(RuntimeActivationLifecycleError, match="cleanup incomplete"):
        lifecycle.close()

    assert lifecycle.state == lifecycle.FAILED_CLOSED
    assert lifecycle.installed is True
    assert lifecycle.policy in sys.meta_path
    assert lifecycle.finder in sys.meta_path

    lifecycle.finder.uninstall = original_uninstall
    lifecycle.close()
    assert lifecycle.state == lifecycle.CLOSED
    assert lifecycle.finder not in sys.meta_path
    assert lifecycle.policy not in sys.meta_path


def test_activation_grant_cannot_be_reused_by_another_lifecycle():
    grant, _ = make_grant()
    first = RuntimeActivationLifecycle(grant).install()
    first.close()

    second = RuntimeActivationLifecycle(grant)
    with pytest.raises(RuntimeActivationLifecycleError, match="already been consumed"):
        second.install()

    assert second.state == second.CLOSED
    assert second.installed is False


def test_lifecycle_rejects_non_main_thread_or_multithreaded_bootstrap(monkeypatch):
    grant, _ = make_grant()
    lifecycle = RuntimeActivationLifecycle(grant)
    monkeypatch.setattr(lifecycle, "_single_threaded_bootstrap", lambda: (_ for _ in ()).throw(
        RuntimeActivationLifecycleError("Runtime activation requires single-threaded main-thread bootstrap")
    ))

    with pytest.raises(RuntimeActivationLifecycleError, match="single-threaded"):
        lifecycle.install()

    assert lifecycle.state == lifecycle.NEW
