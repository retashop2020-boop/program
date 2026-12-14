from __future__ import annotations

import json
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any


class EventQueue:
    def __init__(self, database: str | Path):
        self.database = str(database)
        Path(self.database).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self):
        connection = sqlite3.connect(
            self.database, timeout=10, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self):
        with self._connect() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_key TEXT NOT NULL UNIQUE,
                    chat_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    lease_token TEXT,
                    lease_until REAL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_events_delivery
                ON events(status, lease_until, id)
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS watcher_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)

    def get_update_offset(self) -> int:
        with self._connect() as db:
            row = db.execute(
                "SELECT value FROM watcher_state WHERE key = 'update_offset'"
            ).fetchone()
            return int(row["value"]) if row else 0

    def commit_poll_batch(
        self,
        updates: list[dict[str, Any]],
        events: list[dict[str, Any]],
    ) -> int:
        """Persist matching events and Telegram's next offset atomically."""
        if not updates:
            return self.get_update_offset()

        next_offset = max(int(item["update_id"]) for item in updates) + 1
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            for event in events:
                chat_id = str(event["chat_id"])
                message_id = str(event["message_id"])
                db.execute(
                    """
                    INSERT OR IGNORE INTO events
                    (event_key, chat_id, message_id, payload, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        f"{chat_id}:{message_id}",
                        chat_id,
                        message_id,
                        json.dumps(event, ensure_ascii=False),
                        time.time(),
                    ),
                )
            db.execute(
                """
                INSERT INTO watcher_state(key, value)
                VALUES ('update_offset', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (str(max(next_offset, self._get_offset_in_transaction(db))),),
            )
            db.commit()
            return self.get_update_offset()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _get_offset_in_transaction(db) -> int:
        row = db.execute(
            "SELECT value FROM watcher_state WHERE key = 'update_offset'"
        ).fetchone()
        return int(row["value"]) if row else 0

    def enqueue(self, chat_id: str, message_id: str,
                payload: dict[str, Any]) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                """
                INSERT OR IGNORE INTO events
                (event_key, chat_id, message_id, payload, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    f"{chat_id}:{message_id}", str(chat_id), str(message_id),
                    json.dumps(payload, ensure_ascii=False), time.time(),
                ),
            )
            return cursor.rowcount == 1

    def lease_next(self, lease_seconds: int = 60):
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            row = db.execute(
                """
                SELECT * FROM events
                WHERE status = 'pending'
                   OR (status = 'leased' AND lease_until < ?)
                ORDER BY id LIMIT 1
                """,
                (now,),
            ).fetchone()
            if row is None:
                db.commit()
                return None

            token = str(uuid.uuid4())
            db.execute(
                """
                UPDATE events
                SET status = 'leased', lease_token = ?, lease_until = ?,
                    attempts = attempts + 1
                WHERE id = ?
                """,
                (token, now + lease_seconds, row["id"]),
            )
            db.commit()
            return {
                "id": row["id"],
                "event_key": row["event_key"],
                "payload": json.loads(row["payload"]),
                "lease_token": token,
                "attempts": row["attempts"] + 1,
            }
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def ack(self, event_id: int, lease_token: str) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                """
                DELETE FROM events
                WHERE id = ? AND status = 'leased' AND lease_token = ?
                """,
                (event_id, lease_token),
            )
            return cursor.rowcount == 1

    def nack(self, event_id: int, lease_token: str) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                """
                UPDATE events
                SET status = 'pending', lease_token = NULL, lease_until = NULL
                WHERE id = ? AND status = 'leased' AND lease_token = ?
                """,
                (event_id, lease_token),
            )
            return cursor.rowcount == 1

    def pending_count(self) -> int:
        with self._connect() as db:
            row = db.execute("SELECT COUNT(*) AS total FROM events").fetchone()
            return row["total"]
