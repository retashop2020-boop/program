from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any


class TelegramEventQueue:
    """SQLite-backed durable queue with deduplication and atomic leases."""

    def __init__(self, database: str | Path):
        self.database = str(database)
        Path(self.database).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout = 15000")
        return db

    def _initialize(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.execute("""
                CREATE TABLE IF NOT EXISTS telegram_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK(status IN ('pending', 'leased', 'processing', 'interrupted')),
                    lease_token TEXT,
                    lease_until REAL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS telegram_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_telegram_events_claim
                ON telegram_events(status, lease_until, id)
            """)

    def enqueue(self, event: dict[str, Any]) -> bool:
        event_id = str(event["event_id"])
        with self._connect() as db:
            result = db.execute(
                """INSERT OR IGNORE INTO telegram_events
                   (event_id, payload, created_at) VALUES (?, ?, ?)""",
                (event_id, json.dumps(event, ensure_ascii=False), time.time()),
            )
            return result.rowcount == 1

    def get_update_offset(self) -> int:
        with self._connect() as db:
            row = db.execute(
                "SELECT value FROM telegram_state WHERE key='update_offset'"
            ).fetchone()
            return int(row["value"]) if row else 0

    def commit_poll_batch(
        self, updates: list[dict[str, Any]], events: list[dict[str, Any]]
    ) -> int:
        """Atomically persist matching events and advance Telegram's update offset."""
        if not updates:
            return self.get_update_offset()
        next_offset = max(int(update["update_id"]) for update in updates) + 1
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            for event in events:
                db.execute(
                    """INSERT OR IGNORE INTO telegram_events
                       (event_id, payload, created_at) VALUES (?, ?, ?)""",
                    (
                        str(event["event_id"]),
                        json.dumps(event, ensure_ascii=False),
                        time.time(),
                    ),
                )
            current = db.execute(
                "SELECT value FROM telegram_state WHERE key='update_offset'"
            ).fetchone()
            current_offset = int(current["value"]) if current else 0
            committed_offset = max(current_offset, next_offset)
            db.execute(
                """INSERT INTO telegram_state(key, value) VALUES ('update_offset', ?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                (str(committed_offset),),
            )
            db.commit()
            return committed_offset
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def lease_next(self, lease_seconds: int = 120) -> dict[str, Any] | None:
        if lease_seconds <= 0:
            raise ValueError("lease_seconds must be positive")
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            row = db.execute(
                """SELECT id, event_id, payload, attempts
                   FROM telegram_events
                   WHERE status = 'pending'
                      OR (status = 'leased' AND lease_until <= ?)
                   ORDER BY id LIMIT 1""",
                (now,),
            ).fetchone()
            if row is None:
                db.commit()
                return None
            token = uuid.uuid4().hex
            attempts = row["attempts"] + 1
            db.execute(
                """UPDATE telegram_events
                   SET status='leased', lease_token=?, lease_until=?, attempts=?
                   WHERE id=?""",
                (token, now + lease_seconds, attempts, row["id"]),
            )
            db.commit()
            return {
                "id": row["id"],
                "event_id": row["event_id"],
                "payload": json.loads(row["payload"]),
                "lease_token": token,
                "attempts": attempts,
            }
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def mark_started(self, item_id: int, lease_token: str) -> bool:
        with self._connect() as db:
            result = db.execute(
                "UPDATE telegram_events SET status='processing' WHERE id=? AND status='leased' AND lease_token=?",
                (item_id, lease_token),
            )
            return result.rowcount == 1

    def mark_interrupted(self, item_id: int, lease_token: str) -> bool:
        with self._connect() as db:
            result = db.execute(
                "UPDATE telegram_events SET status='interrupted', lease_until=NULL WHERE id=? AND status='processing' AND lease_token=?",
                (item_id, lease_token),
            )
            return result.rowcount == 1

    def recover_interrupted(self) -> int:
        """Mark abandoned processing items for manual review; call only after workers stop."""
        with self._connect() as db:
            result = db.execute(
                "UPDATE telegram_events SET status='interrupted', lease_until=NULL WHERE status='processing'"
            )
            return result.rowcount

    def requeue_interrupted(self, event_id: str) -> bool:
        """Explicit operator decision to retry an interrupted event."""
        with self._connect() as db:
            result = db.execute(
                "UPDATE telegram_events SET status='pending', lease_token=NULL, lease_until=NULL WHERE event_id=? AND status='interrupted'",
                (event_id,),
            )
            return result.rowcount == 1

    def ack(self, item_id: int, lease_token: str) -> bool:
        with self._connect() as db:
            result = db.execute(
                "DELETE FROM telegram_events WHERE id=? AND status='processing' AND lease_token=?",
                (item_id, lease_token),
            )
            return result.rowcount == 1

    def nack(self, item_id: int, lease_token: str) -> bool:
        with self._connect() as db:
            result = db.execute(
                """UPDATE telegram_events
                   SET status='pending', lease_token=NULL, lease_until=NULL
                   WHERE id=? AND status='leased' AND lease_token=?""",
                (item_id, lease_token),
            )
            return result.rowcount == 1

    def count(self) -> int:
        with self._connect() as db:
            return int(db.execute("SELECT COUNT(*) FROM telegram_events").fetchone()[0])
