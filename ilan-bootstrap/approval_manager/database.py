from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS approval_requests (
    request_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    tool_arguments_json TEXT NOT NULL,
    arguments_hash TEXT NOT NULL CHECK (
        length(arguments_hash) = 64
        AND arguments_hash NOT GLOB '*[^0-9a-f]*'
    ),
    preview TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'created', 'pending_delivery', 'pending_approval',
        'needs_information', 'approved', 'rejected', 'expired',
        'executing', 'completed', 'failed', 'cancelled', 'interrupted'
    )),
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    telegram_chat_id TEXT,
    telegram_message_id TEXT,
    schema_version INTEGER NOT NULL DEFAULT 1 CHECK (schema_version >= 1),
    UNIQUE (telegram_chat_id, telegram_message_id)
);

CREATE TABLE IF NOT EXISTS approval_decisions (
    decision_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    approver_id TEXT NOT NULL,
    approver_type TEXT NOT NULL CHECK (approver_type = 'igor'),
    decision TEXT NOT NULL CHECK (
        decision IN ('approve', 'reject', 'request_info')
    ),
    arguments_hash TEXT NOT NULL CHECK (
        length(arguments_hash) = 64
        AND arguments_hash NOT GLOB '*[^0-9a-f]*'
    ),
    telegram_chat_id TEXT NOT NULL,
    telegram_message_id TEXT NOT NULL,
    reply_to_message_id TEXT NOT NULL,
    reason TEXT,
    decided_at TEXT NOT NULL,
    UNIQUE (decision_id, request_id),
    UNIQUE (telegram_chat_id, telegram_message_id),
    FOREIGN KEY (request_id)
        REFERENCES approval_requests(request_id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_one_final_decision_per_request
ON approval_decisions(request_id)
WHERE decision IN ('approve', 'reject');

CREATE TABLE IF NOT EXISTS approval_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    event_data TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (request_id)
        REFERENCES approval_requests(request_id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS approval_executions (
    execution_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    decision_id TEXT NOT NULL,
    attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
    status TEXT NOT NULL CHECK (status IN (
        'started', 'completed', 'failed', 'recovery_required'
    )),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    result TEXT,
    error TEXT,
    recovery_status TEXT,
    UNIQUE (request_id, attempt_number),
    FOREIGN KEY (request_id)
        REFERENCES approval_requests(request_id) ON DELETE RESTRICT,
    FOREIGN KEY (decision_id, request_id)
        REFERENCES approval_decisions(decision_id, request_id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_execution
ON approval_executions(request_id)
WHERE status IN ('started', 'recovery_required');

CREATE INDEX IF NOT EXISTS idx_requests_status_expiry
ON approval_requests(status, expires_at);
CREATE INDEX IF NOT EXISTS idx_decisions_request
ON approval_decisions(request_id, decided_at);
CREATE INDEX IF NOT EXISTS idx_events_request
ON approval_events(request_id, event_id);
CREATE INDEX IF NOT EXISTS idx_executions_request
ON approval_executions(request_id, attempt_number);

CREATE TRIGGER IF NOT EXISTS trg_request_payload_immutable
BEFORE UPDATE OF conversation_id, tool_name, tool_arguments_json, arguments_hash
ON approval_requests
BEGIN
    SELECT RAISE(ABORT, 'approval request payload is immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_approval_events_no_update
BEFORE UPDATE ON approval_events
BEGIN
    SELECT RAISE(ABORT, 'approval events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_approval_events_no_delete
BEFORE DELETE ON approval_events
BEGIN
    SELECT RAISE(ABORT, 'approval events are append-only');
END;

CREATE TRIGGER IF NOT EXISTS trg_execution_requires_approval
BEFORE INSERT ON approval_executions
WHEN (
    SELECT decision FROM approval_decisions
    WHERE decision_id = NEW.decision_id AND request_id = NEW.request_id
) IS NOT 'approve'
BEGIN
    SELECT RAISE(ABORT, 'execution requires an approve decision');
END;
"""


class ApprovalDatabase:
    """Owns the independent SQLite database used by Approval Manager."""

    def __init__(self, database_path: str | Path):
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().parent.mkdir(
                parents=True, exist_ok=True
            )
        self.initialize()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(
            self.database_path,
            timeout=15,
            isolation_level=None,
        )
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 15000")
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise

    def initialize(self) -> None:
        with self.connection() as db:
            version = int(db.execute("PRAGMA user_version").fetchone()[0])
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"Database schema {version} is newer than supported "
                    f"version {SCHEMA_VERSION}"
                )
            if self.database_path != ":memory:":
                db.execute("PRAGMA journal_mode = WAL")
            db.executescript(_SCHEMA)
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
