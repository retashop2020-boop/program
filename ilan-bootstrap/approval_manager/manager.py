from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any

from .canonical import canonical_payload
from .database import ApprovalDatabase
from .models import (
    DuplicateDecisionError,
    ExecutionStateError,
    InvalidDecisionError,
    InvalidTransitionError,
    RequestNotFoundError,
)


_ALLOWED_TRANSITIONS = {
    "created": {"pending_delivery", "cancelled"},
    "pending_delivery": {"interrupted", "failed", "cancelled"},
    "pending_approval": {"expired", "cancelled"},
    "needs_information": {"pending_delivery", "expired", "cancelled"},
    "approved": {"cancelled"},
    "executing": set(),
    "interrupted": set(),
    "completed": set(),
    "failed": set(),
    "rejected": set(),
    "expired": set(),
    "cancelled": set(),
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace(
        "+00:00", "Z"
    )


def _normalize_utc(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise ValueError("Timestamp must be an ISO-8601 string") from exc
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat(
        timespec="microseconds"
    ).replace("+00:00", "Z")


def _event(
    db: sqlite3.Connection,
    request_id: str,
    event_type: str,
    event_data: dict[str, Any] | None = None,
) -> None:
    db.execute(
        """INSERT INTO approval_events
           (request_id, event_type, event_data, created_at)
           VALUES (?, ?, ?, ?)""",
        (
            request_id,
            event_type,
            json.dumps(event_data or {}, ensure_ascii=False, sort_keys=True),
            _utc_now(),
        ),
    )


class ApprovalManager:
    """Independent persistence and policy core; no Telegram/network dependencies."""

    def __init__(
        self,
        database_path: str,
        *,
        igor_sender_id: str | int,
        allowed_chat_id: str | int,
    ):
        self.database = ApprovalDatabase(database_path)
        self.igor_sender_id = str(igor_sender_id)
        self.allowed_chat_id = str(allowed_chat_id)

    def create_request(
        self,
        *,
        conversation_id: str,
        tool_name: str,
        tool_arguments: dict[str, Any],
        preview: str,
        expires_at: str,
    ) -> dict[str, Any]:
        if not conversation_id or not tool_name:
            raise ValueError("conversation_id and tool_name are required")
        created_at = _utc_now()
        expiry = _normalize_utc(expires_at)
        if expiry <= created_at:
            raise ValueError("expires_at must be later than request creation")
        arguments_json, arguments_hash = canonical_payload(tool_arguments)
        request_id = uuid.uuid4().hex
        with self.database.transaction() as db:
            db.execute(
                """INSERT INTO approval_requests (
                    request_id, conversation_id, tool_name,
                    tool_arguments_json, arguments_hash, preview, status,
                    created_at, expires_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'created', ?, ?)""",
                (
                    request_id, conversation_id, tool_name,
                    arguments_json, arguments_hash, preview,
                    created_at, expiry,
                ),
            )
            _event(db, request_id, "request_created", {
                "tool_name": tool_name,
                "arguments_hash": arguments_hash,
            })
        return self.get_request(request_id)

    def get_request(self, request_id: str) -> dict[str, Any]:
        with self.database.connection() as db:
            row = db.execute(
                "SELECT * FROM approval_requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
        if row is None:
            raise RequestNotFoundError(request_id)
        result = dict(row)
        result["tool_arguments"] = json.loads(result["tool_arguments_json"])
        return result

    def transition_request(
        self,
        request_id: str,
        *,
        expected_status: str,
        new_status: str,
        event_data: dict[str, Any] | None = None,
    ) -> None:
        if new_status not in _ALLOWED_TRANSITIONS.get(expected_status, set()):
            raise InvalidTransitionError(
                f"Transition {expected_status} -> {new_status} is not allowed"
            )
        with self.database.transaction() as db:
            cursor = db.execute(
                """UPDATE approval_requests SET status = ?
                   WHERE request_id = ? AND status = ?""",
                (new_status, request_id, expected_status),
            )
            if cursor.rowcount != 1:
                exists = db.execute(
                    "SELECT 1 FROM approval_requests WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
                if exists is None:
                    raise RequestNotFoundError(request_id)
                raise InvalidTransitionError("Request status changed unexpectedly")
            _event(db, request_id, "status_changed", {
                "from": expected_status,
                "to": new_status,
                **(event_data or {}),
            })

    def mark_delivery_sent(
        self,
        request_id: str,
        *,
        chat_id: str | int,
        message_id: str | int,
    ) -> None:
        chat_id, message_id = str(chat_id), str(message_id)
        if chat_id != self.allowed_chat_id:
            raise InvalidDecisionError("Request was sent to an unapproved chat")
        with self.database.transaction() as db:
            cursor = db.execute(
                """UPDATE approval_requests
                   SET status = 'pending_approval',
                       telegram_chat_id = ?, telegram_message_id = ?
                   WHERE request_id = ? AND status = 'pending_delivery'""",
                (chat_id, message_id, request_id),
            )
            if cursor.rowcount != 1:
                raise InvalidTransitionError(
                    "Only a pending_delivery request can be marked as sent"
                )
            _event(db, request_id, "request_sent", {
                "telegram_chat_id": chat_id,
                "telegram_message_id": message_id,
            })

    def record_decision(
        self,
        request_id: str,
        *,
        sender_id: str | int,
        chat_id: str | int,
        message_id: str | int,
        reply_to_message_id: str | int,
        decision: str,
        arguments_hash: str,
        reason: str | None = None,
    ) -> str:
        sender_id, chat_id = str(sender_id), str(chat_id)
        message_id, reply_to_message_id = str(message_id), str(reply_to_message_id)
        if sender_id != self.igor_sender_id:
            raise InvalidDecisionError("Decision sender is not the configured Igor")
        if chat_id != self.allowed_chat_id:
            raise InvalidDecisionError("Decision came from an unapproved chat")
        if decision not in {"approve", "reject", "request_info"}:
            raise InvalidDecisionError("Unsupported decision type")

        decision_id = uuid.uuid4().hex
        now = _utc_now()
        with self.database.transaction() as db:
            duplicate = db.execute(
                """SELECT 1 FROM approval_decisions
                   WHERE telegram_chat_id = ? AND telegram_message_id = ?""",
                (chat_id, message_id),
            ).fetchone()
            if duplicate is not None:
                raise DuplicateDecisionError("Telegram decision message was already recorded")

            request = db.execute(
                "SELECT * FROM approval_requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if request is None:
                raise RequestNotFoundError(request_id)
            if request["status"] != "pending_approval":
                raise InvalidDecisionError("Request is not awaiting approval")
            if request["telegram_chat_id"] != chat_id:
                raise InvalidDecisionError("Decision chat does not match request chat")
            if request["telegram_message_id"] != reply_to_message_id:
                raise InvalidDecisionError("Reply does not target the request message")
            if request["arguments_hash"] != arguments_hash:
                raise InvalidDecisionError("Arguments hash does not match request")
            if request["expires_at"] <= now:
                raise InvalidDecisionError("Approval request has expired")

            try:
                db.execute(
                    """INSERT INTO approval_decisions (
                        decision_id, request_id, approver_id, approver_type,
                        decision, arguments_hash, telegram_chat_id,
                        telegram_message_id, reply_to_message_id, reason, decided_at
                    ) VALUES (?, ?, ?, 'igor', ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        decision_id, request_id, sender_id, decision,
                        arguments_hash, chat_id, message_id,
                        reply_to_message_id, reason, now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise DuplicateDecisionError(
                    "Telegram decision message or final decision already recorded"
                ) from exc

            new_status = {
                "approve": "approved",
                "reject": "rejected",
                "request_info": "needs_information",
            }[decision]
            db.execute(
                """UPDATE approval_requests SET status = ?
                   WHERE request_id = ? AND status = 'pending_approval'""",
                (new_status, request_id),
            )
            _event(db, request_id, "decision_received", {
                "decision_id": decision_id,
                "decision": decision,
                "arguments_hash": arguments_hash,
            })
        return decision_id

    def start_execution(self, request_id: str) -> str:
        execution_id = uuid.uuid4().hex
        now = _utc_now()
        with self.database.transaction() as db:
            request = db.execute(
                "SELECT * FROM approval_requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if request is None:
                raise RequestNotFoundError(request_id)
            if request["status"] != "approved":
                raise ExecutionStateError("Request is not approved")
            if request["expires_at"] <= now:
                raise ExecutionStateError("Approval has expired")

            decision = db.execute(
                """SELECT decision_id FROM approval_decisions
                   WHERE request_id = ? AND decision = 'approve'
                   ORDER BY decided_at DESC LIMIT 1""",
                (request_id,),
            ).fetchone()
            if decision is None:
                raise ExecutionStateError("No approval decision is recorded")

            attempt = db.execute(
                """SELECT COALESCE(MAX(attempt_number), 0) + 1 AS next_attempt
                   FROM approval_executions WHERE request_id = ?""",
                (request_id,),
            ).fetchone()["next_attempt"]
            db.execute(
                """INSERT INTO approval_executions (
                    execution_id, request_id, decision_id, attempt_number,
                    status, started_at
                ) VALUES (?, ?, ?, ?, 'started', ?)""",
                (execution_id, request_id, decision["decision_id"], attempt, now),
            )
            db.execute(
                """UPDATE approval_requests SET status = 'executing'
                   WHERE request_id = ? AND status = 'approved'""",
                (request_id,),
            )
            _event(db, request_id, "execution_started", {
                "execution_id": execution_id,
                "attempt_number": attempt,
            })
        return execution_id

    def finish_execution(
        self,
        execution_id: str,
        *,
        outcome: str,
        result: str | None = None,
        error: str | None = None,
    ) -> None:
        if outcome not in {"completed", "failed", "interrupted"}:
            raise ExecutionStateError("Unsupported execution outcome")
        now = _utc_now()
        with self.database.transaction() as db:
            execution = db.execute(
                "SELECT * FROM approval_executions WHERE execution_id = ?",
                (execution_id,),
            ).fetchone()
            if execution is None:
                raise ExecutionStateError("Execution does not exist")
            if execution["status"] != "started":
                raise ExecutionStateError("Execution is not active")

            execution_status = (
                "recovery_required" if outcome == "interrupted" else outcome
            )
            db.execute(
                """UPDATE approval_executions
                   SET status = ?, finished_at = ?, result = ?, error = ?,
                       recovery_status = ?
                   WHERE execution_id = ? AND status = 'started'""",
                (
                    execution_status, now, result, error,
                    "inspection_required" if outcome == "interrupted" else None,
                    execution_id,
                ),
            )
            db.execute(
                "UPDATE approval_requests SET status = ? WHERE request_id = ?",
                (outcome, execution["request_id"]),
            )
            _event(db, execution["request_id"], "execution_" + outcome, {
                "execution_id": execution_id,
                "error": error,
            })

    def list_events(self, request_id: str) -> list[dict[str, Any]]:
        with self.database.connection() as db:
            rows = db.execute(
                """SELECT * FROM approval_events
                   WHERE request_id = ? ORDER BY event_id""",
                (request_id,),
            ).fetchall()
        return [dict(row) for row in rows]
