from __future__ import annotations

REQUEST_STATUSES = frozenset({
    "created", "pending_delivery", "pending_approval", "needs_information",
    "approved", "rejected", "expired", "executing", "completed",
    "failed", "cancelled", "interrupted",
})

DECISION_TYPES = frozenset({"approve", "reject", "request_info"})
EXECUTION_STATUSES = frozenset({
    "started", "completed", "failed", "recovery_required",
})

class ApprovalError(Exception):
    """Base exception for Approval Manager errors."""

class InvalidTransitionError(ApprovalError):
    """Raised when a request status transition is not permitted."""

class RequestNotFoundError(ApprovalError):
    """Raised when the requested approval record does not exist."""

class InvalidDecisionError(ApprovalError):
    """Raised when an approval decision fails validation."""

class DuplicateDecisionError(ApprovalError):
    """Raised when a Telegram decision message or final decision is repeated."""

class ExecutionStateError(ApprovalError):
    """Raised when an execution cannot safely change state."""
