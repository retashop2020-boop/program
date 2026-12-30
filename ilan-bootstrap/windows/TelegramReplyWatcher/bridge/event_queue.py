from __future__ import annotations

import hashlib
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
                CREATE TABLE IF NOT EXISTS delivery_receipts (
                    event_key TEXT PRIMARY KEY,
                    outcome TEXT NOT NULL,
                    detail TEXT,
                    created_at REAL NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS approval_delivery_receipts (
                    request_id TEXT NOT NULL,
                    destination TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    detail TEXT,
                    created_at REAL NOT NULL,
                    PRIMARY KEY(request_id, destination)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS delivery_stage_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT,
                    event_key TEXT,
                    stage TEXT NOT NULL,
                    outcome TEXT NOT NULL,
                    detail TEXT,
                    created_at REAL NOT NULL
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_delivery_stage_request
                ON delivery_stage_log(request_id, id)
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS watcher_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS approval_requests (
                    request_id TEXT PRIMARY KEY,
                    mission_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    details TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    delivery_expires_at REAL,
                    decided_at REAL,
                    notification_chat_id TEXT,
                    notification_message_id TEXT,
                    notification_header_message_id TEXT,
                    origin_chat_id TEXT,
                    origin_message_id TEXT,
                    decision_source TEXT
                )
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(approval_requests)")}
            if "notification_chat_id" not in columns:
                db.execute("ALTER TABLE approval_requests ADD COLUMN notification_chat_id TEXT")
            if "notification_message_id" not in columns:
                db.execute("ALTER TABLE approval_requests ADD COLUMN notification_message_id TEXT")
            if "notification_header_message_id" not in columns:
                db.execute("ALTER TABLE approval_requests ADD COLUMN notification_header_message_id TEXT")
            if "origin_chat_id" not in columns:
                db.execute("ALTER TABLE approval_requests ADD COLUMN origin_chat_id TEXT")
            if "origin_message_id" not in columns:
                db.execute("ALTER TABLE approval_requests ADD COLUMN origin_message_id TEXT")
            if "decision_source" not in columns:
                db.execute("ALTER TABLE approval_requests ADD COLUMN decision_source TEXT")
            if "delivery_expires_at" not in columns:
                db.execute("ALTER TABLE approval_requests ADD COLUMN delivery_expires_at REAL")
                db.execute(
                    "UPDATE approval_requests SET delivery_expires_at = expires_at WHERE tool_name = 'approval_transport_test'"
                )
            db.execute("""
                CREATE TABLE IF NOT EXISTS approval_decisions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    decision_key TEXT NOT NULL UNIQUE,
                    request_id TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    decision TEXT NOT NULL CHECK(decision IN ('approved', 'rejected')),
                    sender_id TEXT NOT NULL,
                    chat_id TEXT NOT NULL,
                    reply_to_message_id TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    processed_at REAL,
                    decision_source TEXT NOT NULL DEFAULT 'chatgpt_via_igor_bot'
                )
            """)
            decision_columns = {row["name"] for row in db.execute("PRAGMA table_info(approval_decisions)")}
            if "decision_source" not in decision_columns:
                db.execute("ALTER TABLE approval_decisions ADD COLUMN decision_source TEXT NOT NULL DEFAULT 'chatgpt_via_igor_bot'")
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_approval_decisions_status
                ON approval_decisions(status, id)
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS telegram_outbox (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    outbox_key TEXT NOT NULL UNIQUE,
                    chat_id TEXT NOT NULL,
                    reply_to_message_id TEXT NOT NULL,
                    text TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at REAL NOT NULL,
                    sent_at REAL,
                    telegram_message_id TEXT
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_telegram_outbox_status
                ON telegram_outbox(status, id)
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS chatgpt_approval_decisions (
                    request_id TEXT PRIMARY KEY,
                    payload_hash TEXT NOT NULL,
                    decision TEXT NOT NULL CHECK(decision IN ('approved', 'rejected')),
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at REAL NOT NULL,
                    processed_at REAL
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_approval_requests_status
                ON approval_requests(status, expires_at, created_at)
            """)

    def queue_chatgpt_approval_reply(
        self, request_id: str, payload_hash: str, decision: str,
        ilan_bot_username: str = "IlanForChatBot",
    ) -> bool:
        if decision not in {"approved", "rejected"}:
            return False
        if not request_id or not payload_hash or not ilan_bot_username:
            return False
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            request = db.execute(
                """
                SELECT payload_hash, status, expires_at, tool_name,
                       notification_chat_id, notification_message_id
                FROM approval_requests WHERE request_id = ?
                """,
                (request_id,),
            ).fetchone()
            if (
                request is None
                or request["tool_name"] == "approval_transport_test"
                or request["status"] != "pending"
                or request["expires_at"] <= now
                or request["payload_hash"] != payload_hash
            ):
                db.commit()
                return False
            if not request["notification_chat_id"] or not request["notification_message_id"]:
                cursor = db.execute(
                    """
                    INSERT OR IGNORE INTO chatgpt_approval_decisions
                    (request_id, payload_hash, decision, status, created_at)
                    VALUES (?, ?, ?, 'pending', ?)
                    """,
                    (request_id, payload_hash, decision, now),
                )
                db.commit()
                return cursor.rowcount == 1
            command = (
                f"/ilan_approve@{ilan_bot_username} {request_id} {payload_hash}"
                if decision == "approved"
                else f"/ilan_reject@{ilan_bot_username} {request_id} {payload_hash}"
            )
            cursor = db.execute(
                """
                INSERT OR IGNORE INTO telegram_outbox
                (outbox_key, chat_id, reply_to_message_id, text, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    f"chatgpt-approval:{request_id}:{payload_hash}",
                    request["notification_chat_id"],
                    request["notification_message_id"],
                    command,
                    now,
                ),
            )
            db.commit()
            return cursor.rowcount == 1
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def pending_telegram_outbox(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                """
                SELECT o.id, o.outbox_key, o.chat_id, o.reply_to_message_id, o.text
                FROM telegram_outbox AS o
                JOIN approval_requests AS a
                  ON o.outbox_key = 'chatgpt-approval:' || a.request_id || ':' || a.payload_hash
                WHERE o.status = 'pending'
                  AND a.status = 'pending'
                  AND a.expires_at > ?
                ORDER BY o.id LIMIT ?
                """,
                (time.time(), limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_telegram_outbox_sent(self, outbox_key: str, message_id: str) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                """
                UPDATE telegram_outbox
                SET status = 'sent', sent_at = ?, telegram_message_id = ?
                WHERE outbox_key = ? AND status = 'pending'
                """,
                (time.time(), str(message_id), outbox_key),
            )
            return cursor.rowcount == 1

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
                # Approval headers already have an authoritative packet event
                # created atomically with the approval request. Never enqueue a
                # second trigger from the later Telegram echo.
                if event.get("approval_candidate") is True:
                    continue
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

    def lease_next(self, lease_seconds: int = 180):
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
            payload = json.loads(row["payload"])
            packet = payload.get("approval_packet")
            if isinstance(packet, dict) and packet.get("request_id"):
                request = db.execute(
                    """
                    SELECT status, expires_at, delivery_expires_at, tool_name, notification_chat_id,
                           notification_header_message_id, notification_message_id
                    FROM approval_requests WHERE request_id = ?
                    """,
                    (packet["request_id"],),
                ).fetchone()
                if request is not None:
                    if (
                        request["status"] == "pending"
                        and (
                            (
                                request["tool_name"] == "approval_transport_test"
                                and request["delivery_expires_at"] is not None
                                and request["delivery_expires_at"] <= now
                            )
                            or (
                                request["tool_name"] != "approval_transport_test"
                                and request["expires_at"] <= now
                            )
                        )
                    ):
                        db.execute(
                            "UPDATE approval_requests SET status = 'expired' WHERE request_id = ? AND status = 'pending'",
                            (packet["request_id"],),
                        )
                        db.execute(
                            """
                            UPDATE chatgpt_approval_decisions
                            SET status = 'expired', processed_at = ?
                            WHERE request_id = ? AND status = 'pending'
                            """,
                            (now, packet["request_id"]),
                        )
                        packet["request_status"] = "expired"
                    else:
                        packet["request_status"] = request["status"]
                    packet["telegram"] = {
                        "chat_id": request["notification_chat_id"],
                        "header_message_id": request["notification_header_message_id"],
                        "final_prompt_message_id": request["notification_message_id"],
                        "bindings_pending": not bool(request["notification_message_id"]),
                    }
                    db.execute(
                        "UPDATE events SET payload = ? WHERE id = ?",
                        (json.dumps(payload, ensure_ascii=False), row["id"]),
                    )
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
                "payload": payload,
                "lease_token": token,
                "attempts": row["attempts"] + 1,
            }
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def ack(
        self, event_id: int, lease_token: str,
        outcome: str | None = None, detail: str | None = None,
    ) -> bool:
        if outcome not in {"chatgpt_message_observed", "assistant_response_observed"}:
            return False
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """
                SELECT event_key, payload FROM events
                WHERE id = ? AND status = 'leased' AND lease_token = ?
                """,
                (event_id, lease_token),
            ).fetchone()
            if row is None:
                db.commit()
                return False
            now = time.time()
            db.execute(
                """
                INSERT INTO delivery_receipts(event_key, outcome, detail, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (row["event_key"], outcome, str(detail or "")[:500], now),
            )
            payload = json.loads(row["payload"])
            packet = payload.get("approval_packet")
            if isinstance(packet, dict) and packet.get("request_id"):
                db.execute(
                    """
                    INSERT OR IGNORE INTO approval_delivery_receipts
                    (request_id, destination, outcome, detail, created_at)
                    VALUES (?, 'chatgpt', ?, ?, ?)
                    """,
                    (packet["request_id"], outcome, str(detail or "")[:500], now),
                )
            db.execute(
                "DELETE FROM events WHERE id = ? AND status = 'leased' AND lease_token = ?",
                (event_id, lease_token),
            )
            db.commit()
            return True
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def ack_approval_not_pending(
        self, event_id: int, lease_token: str,
        request_id: str, payload_hash: str, detail: str | None = None,
    ) -> bool:
        """Retire an approval event only after proving its request is no longer actionable."""
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            event = db.execute(
                """
                SELECT event_key, payload FROM events
                WHERE id = ? AND status = 'leased' AND lease_token = ?
                """,
                (event_id, lease_token),
            ).fetchone()
            if event is None:
                db.commit()
                return False
            payload = json.loads(event["payload"])
            packet = payload.get("approval_packet")
            if (
                not isinstance(packet, dict)
                or packet.get("request_id") != request_id
                or packet.get("payload_hash") != payload_hash
            ):
                db.commit()
                return False
            request = db.execute(
                """
                SELECT payload_hash, status, expires_at, delivery_expires_at, tool_name
                FROM approval_requests WHERE request_id = ?
                """,
                (request_id,),
            ).fetchone()
            if request is None or request["payload_hash"] != payload_hash:
                db.commit()
                return False
            now = time.time()
            status = request["status"]
            if (
                status == "pending"
                and (
                    (
                        request["tool_name"] == "approval_transport_test"
                        and request["delivery_expires_at"] is not None
                        and request["delivery_expires_at"] <= now
                    )
                    or (
                        request["tool_name"] != "approval_transport_test"
                        and request["expires_at"] <= now
                    )
                )
            ):
                db.execute(
                    """
                    UPDATE approval_requests SET status = 'expired'
                    WHERE request_id = ? AND status = 'pending' AND expires_at <= ?
                    """,
                    (request_id, now),
                )
                db.execute(
                    """
                    UPDATE chatgpt_approval_decisions
                    SET status = 'expired', processed_at = ?
                    WHERE request_id = ? AND status = 'pending'
                    """,
                    (now, request_id),
                )
                status = "expired"
            if status == "pending":
                db.commit()
                return False
            db.execute(
                """
                INSERT INTO delivery_receipts(event_key, outcome, detail, created_at)
                VALUES (?, 'approval_not_pending_not_dispatched', ?, ?)
                """,
                (
                    event["event_key"],
                    str(detail or f"Approval request status: {status}")[:500],
                    now,
                ),
            )
            db.execute(
                "DELETE FROM events WHERE id = ? AND status = 'leased' AND lease_token = ?",
                (event_id, lease_token),
            )
            db.commit()
            return True
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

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

    def create_approval_request(
        self,
        *,
        request_id: str,
        mission_id: str,
        tool_name: str,
        details: dict[str, Any],
        timeout_seconds: int,
        origin: dict[str, Any] | None = None,
        delivery_timeout_seconds: int | None = None,
    ) -> dict[str, str | None]:
        encoded = json.dumps(
            details, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        bound_payload = json.dumps(
            {"mission_id": mission_id, "tool_name": tool_name, "details": details},
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
        payload_hash = hashlib.sha256(bound_payload.encode("utf-8")).hexdigest()
        now = time.time()
        expires_at = now + timeout_seconds
        delivery_expires_at = (
            now + (delivery_timeout_seconds if delivery_timeout_seconds is not None else timeout_seconds)
            if tool_name == "approval_transport_test" else None
        )
        if delivery_timeout_seconds is not None and (
            isinstance(delivery_timeout_seconds, bool)
            or not isinstance(delivery_timeout_seconds, int)
            or delivery_timeout_seconds <= 0
        ):
            raise ValueError("Delivery timeout must be a positive integer")
        if delivery_timeout_seconds is not None and tool_name != "approval_transport_test":
            raise ValueError("Delivery timeout is only valid for transport-only requests")
        origin_chat_id = str(origin.get("chat_id")) if origin and origin.get("chat_id") else None
        origin_message_id = str(origin.get("message_id")) if origin and origin.get("message_id") else None
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """
                INSERT INTO approval_requests
                (request_id, mission_id, tool_name, details, payload_hash,
                 status, created_at, expires_at, delivery_expires_at, origin_chat_id, origin_message_id)
                VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)
                """,
                (
                    request_id, mission_id, tool_name, encoded, payload_hash,
                    now, expires_at, delivery_expires_at, origin_chat_id, origin_message_id,
                ),
            )
            if origin_chat_id and origin_message_id:
                packet = {
                    "schema_version": 1,
                    "transport_only": tool_name == "approval_transport_test",
                    "request_status": "pending",
                    "request_id": request_id,
                    "mission_id": mission_id,
                    "tool_name": tool_name,
                    "details": details,
                    "payload_hash": payload_hash,
                    "expires_at": expires_at,
                    "delivery_expires_at": delivery_expires_at,
                    "origin": {
                        "chat_id": origin_chat_id,
                        "message_id": origin_message_id,
                    },
                    "telegram": {
                        "chat_id": None,
                        "header_message_id": None,
                        "final_prompt_message_id": None,
                        "bindings_pending": True,
                    },
                }
                event_payload = {
                    "schema_version": 1,
                    "event": "telegram_reply",
                    "chat_id": origin_chat_id,
                    "message_id": origin_message_id,
                    "original_message_id": origin_message_id,
                    "approval_candidate": True,
                    "approval_packet": packet,
                }
                db.execute(
                    """
                    INSERT OR IGNORE INTO events
                    (event_key, chat_id, message_id, payload, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        f"approval:{request_id}", origin_chat_id, request_id,
                        json.dumps(event_payload, ensure_ascii=False), now,
                    ),
                )
            db.commit()
        return {
            "request_id": request_id,
            "payload_hash": payload_hash,
            "origin_chat_id": origin_chat_id,
            "origin_message_id": origin_message_id,
        }

    def record_approval_header(
        self, request_id: str, chat_id: str, header_message_id: str
    ) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                """
                UPDATE approval_requests
                SET notification_chat_id = ?, notification_header_message_id = ?
                WHERE request_id = ? AND status = 'pending'
                  AND origin_chat_id = ? AND notification_header_message_id IS NULL
                """,
                (str(chat_id), str(header_message_id), request_id, str(chat_id)),
            )
            return cursor.rowcount == 1

    def record_approval_notification(
        self, request_id: str, chat_id: str, message_id: str,
        header_message_id: str | None = None,
    ) -> bool:
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            cursor = db.execute(
                """
                UPDATE approval_requests
                SET notification_chat_id = ?, notification_message_id = ?,
                    notification_header_message_id = ?
                WHERE request_id = ?
                  AND notification_message_id IS NULL
                """,
                (
                    str(chat_id), str(message_id),
                    str(header_message_id) if header_message_id else None,
                    request_id,
                ),
            )
            if cursor.rowcount == 1:
                pending = db.execute(
                    """
                    SELECT payload_hash, decision FROM chatgpt_approval_decisions
                    WHERE request_id = ? AND status = 'pending'
                    """,
                    (request_id,),
                ).fetchone()
                request = db.execute(
                    """
                    SELECT status, expires_at, payload_hash
                    FROM approval_requests WHERE request_id = ?
                    """,
                    (request_id,),
                ).fetchone()
                if pending is not None and request is not None:
                    if (
                        request["status"] == "pending"
                        and request["expires_at"] > now
                        and request["payload_hash"] == pending["payload_hash"]
                    ):
                        command = (
                            f"/ilan_approve@IlanForChatBot {request_id} {pending['payload_hash']}"
                            if pending["decision"] == "approved"
                            else f"/ilan_reject@IlanForChatBot {request_id} {pending['payload_hash']}"
                        )
                        db.execute(
                            """
                            INSERT OR IGNORE INTO telegram_outbox
                            (outbox_key, chat_id, reply_to_message_id, text, created_at)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (
                                f"chatgpt-approval:{request_id}:{pending['payload_hash']}",
                                str(chat_id), str(message_id), command, now,
                            ),
                        )
                        db.execute(
                            """
                            UPDATE chatgpt_approval_decisions
                            SET status = 'queued', processed_at = ?
                            WHERE request_id = ? AND status = 'pending'
                            """,
                            (now, request_id),
                        )
                    else:
                        db.execute(
                            """
                            UPDATE chatgpt_approval_decisions
                            SET status = 'ignored', processed_at = ?
                            WHERE request_id = ? AND status = 'pending'
                            """,
                            (now, request_id),
                        )
            db.commit()
            return cursor.rowcount == 1
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def clear_approval_header(self, request_id: str) -> bool:
        with self._connect() as db:
            cursor = db.execute(
                """
                UPDATE approval_requests
                SET notification_header_message_id = NULL
                WHERE request_id = ? AND status = 'pending'
                  AND notification_message_id IS NULL
                """,
                (request_id,),
            )
            return cursor.rowcount == 1

    def get_approval_packet_for_event(
        self, chat_id: str, origin_message_id: str, header_message_id: str
    ) -> dict[str, Any] | None:
        with self._connect() as db:
            rows = db.execute(
                """
                SELECT request_id, mission_id, tool_name, details, payload_hash,
                       expires_at, delivery_expires_at, notification_chat_id, notification_message_id,
                       notification_header_message_id, origin_chat_id, origin_message_id,
                       status
                FROM approval_requests
                WHERE (
                    status IN ('pending', 'expired', 'approved', 'rejected')
                    OR tool_name = 'approval_transport_test'
                )
                  AND notification_chat_id = ? AND origin_chat_id = ?
                  AND origin_message_id = ?
                  AND notification_header_message_id = ?
                LIMIT 2
                """,
                (
                    str(chat_id), str(chat_id), str(origin_message_id),
                    str(header_message_id),
                ),
            ).fetchall()
        if len(rows) != 1:
            return None
        row = rows[0]
        if not row["notification_message_id"]:
            return {"status": "pending"}
        details = json.loads(row["details"])
        bound_payload = json.dumps(
            {
                "mission_id": row["mission_id"],
                "tool_name": row["tool_name"],
                "details": details,
            },
            ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        )
        actual_hash = hashlib.sha256(bound_payload.encode("utf-8")).hexdigest()
        if actual_hash != row["payload_hash"]:
            return None
        request_id = row["request_id"]
        return {
            "schema_version": 1,
            "transport_only": row["tool_name"] == "approval_transport_test",
            "request_status": row["status"],
            "request_id": request_id,
            "mission_id": row["mission_id"],
            "tool_name": row["tool_name"],
            "details": details,
            "payload_hash": row["payload_hash"],
            "expires_at": row["expires_at"],
            "delivery_expires_at": row["delivery_expires_at"],
            "origin": {
                "chat_id": str(row["origin_chat_id"]),
                "message_id": str(row["origin_message_id"]),
            },
            "telegram": {
                "chat_id": str(row["notification_chat_id"]),
                "header_message_id": str(row["notification_header_message_id"]),
                "details_threaded_under_header": True,
                "final_prompt_message_id": str(row["notification_message_id"]),
                "final_prompt_commands": [
                    f"/ilan_approve@IlanForChatBot {request_id} {row['payload_hash']}",
                    f"/ilan_reject@IlanForChatBot {request_id} {row['payload_hash']}",
                ],
            },
        }

    def enqueue_approval_request_event(self, request_id: str) -> bool:
        """Queue the complete approval packet for ChatGPT as soon as the request exists."""
        with self._connect() as db:
            row = db.execute(
                """
                SELECT request_id, mission_id, tool_name, details, payload_hash,
                       status, expires_at, delivery_expires_at, origin_chat_id, origin_message_id,
                       notification_chat_id, notification_header_message_id,
                       notification_message_id
                FROM approval_requests WHERE request_id = ?
                """,
                (request_id,),
            ).fetchone()
            if row is None or not row["origin_chat_id"] or not row["origin_message_id"]:
                return False
            details = json.loads(row["details"])
            packet = {
                "schema_version": 1,
                "transport_only": row["tool_name"] == "approval_transport_test",
                "request_status": row["status"],
                "request_id": row["request_id"],
                "mission_id": row["mission_id"],
                "tool_name": row["tool_name"],
                "details": details,
                "payload_hash": row["payload_hash"],
                "expires_at": row["expires_at"],
                "delivery_expires_at": row["delivery_expires_at"],
                "origin": {
                    "chat_id": str(row["origin_chat_id"]),
                    "message_id": str(row["origin_message_id"]),
                },
                "telegram": {
                    "chat_id": row["notification_chat_id"],
                    "header_message_id": row["notification_header_message_id"],
                    "final_prompt_message_id": row["notification_message_id"],
                    "bindings_pending": not bool(row["notification_message_id"]),
                },
            }
            payload = {
                "schema_version": 1,
                "event": "telegram_reply",
                "chat_id": str(row["origin_chat_id"]),
                "message_id": str(row["origin_message_id"]),
                "original_message_id": str(row["origin_message_id"]),
                "approval_candidate": True,
                "approval_packet": packet,
            }
            key = f"approval:{request_id}"
            cursor = db.execute(
                """
                INSERT OR IGNORE INTO events
                (event_key, chat_id, message_id, payload, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    key, str(row["origin_chat_id"]), str(request_id),
                    json.dumps(payload, ensure_ascii=False), time.time(),
                ),
            )
            exists = db.execute(
                "SELECT 1 FROM events WHERE event_key = ?", (key,)
            ).fetchone()
            return cursor.rowcount == 1 or exists is not None

    def record_approval_delivery_receipt(
        self, request_id: str, destination: str, outcome: str, detail: str = ""
    ) -> bool:
        if destination not in {"chatgpt", "extension"}:
            return False
        if outcome not in {"assistant_response_observed", "extension_displayed"}:
            return False
        with self._connect() as db:
            exists = db.execute(
                "SELECT 1 FROM approval_requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if exists is None:
                return False
            cursor = db.execute(
                """
                INSERT OR IGNORE INTO approval_delivery_receipts
                (request_id, destination, outcome, detail, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (request_id, destination, outcome, str(detail)[:500], time.time()),
            )
            receipt = db.execute(
                """
                SELECT 1 FROM approval_delivery_receipts
                WHERE request_id = ? AND destination = ?
                """,
                (request_id, destination),
            ).fetchone()
            return cursor.rowcount == 1 or receipt is not None

    def get_approval_delivery_receipt(
        self, request_id: str, destination: str = "chatgpt"
    ) -> dict[str, Any] | None:
        if destination not in {"chatgpt", "extension"}:
            return None
        with self._connect() as db:
            row = db.execute(
                """
                SELECT outcome, detail, created_at
                FROM approval_delivery_receipts
                WHERE request_id = ? AND destination = ?
                """,
                (request_id, destination),
            ).fetchone()
            if row is None:
                return None
            return {
                "request_id": request_id,
                "destination": destination,
                "outcome": row["outcome"],
                "detail": row["detail"],
                "created_at": row["created_at"],
            }

    def record_delivery_stage(
        self, stage: str, outcome: str, detail: str = "",
        *, request_id: str | None = None, event_key: str | None = None,
    ) -> bool:
        allowed_stages = {
            "lease", "approval-status-lookup", "content-script-dispatch", "queue-ack"
        }
        allowed_outcomes = {"started", "succeeded", "failed", "idle", "skipped"}
        if stage not in allowed_stages or outcome not in allowed_outcomes:
            return False
        with self._connect() as db:
            db.execute(
                """
                INSERT INTO delivery_stage_log
                (request_id, event_key, stage, outcome, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(request_id) if request_id else None,
                    str(event_key) if event_key else None,
                    stage, outcome, str(detail or "")[:500], time.time(),
                ),
            )
        return True

    def get_delivery_stage_history(
        self, request_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                """
                SELECT stage, outcome, detail, created_at
                FROM delivery_stage_log
                WHERE request_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (request_id, max(1, min(int(limit), 200))),
            ).fetchall()
        return [dict(row) for row in rows]

    def enqueue_approval_packet_event(
        self, chat_id: str, origin_message_id: str, header_message_id: str
    ) -> bool:
        """Legacy lookup for approval headers created before immediate packet delivery."""
        packet = self.get_approval_packet_for_event(
            chat_id, origin_message_id, header_message_id
        )
        if not packet or packet.get("status") == "pending":
            return False
        return self.enqueue(
            chat_id,
            header_message_id,
            {
                "schema_version": 1,
                "event": "telegram_reply",
                "chat_id": str(chat_id),
                "message_id": str(header_message_id),
                "original_message_id": str(origin_message_id),
                "approval_candidate": True,
                "approval_packet": packet,
            },
        )

    def enqueue_approval_decision(self, decision: dict[str, Any]) -> bool:
        required = (
            "request_id", "payload_hash", "decision", "sender_id",
            "chat_id", "reply_to_message_id", "message_id",
        )
        if any(not decision.get(key) for key in required):
            return False
        if decision["decision"] not in {"approved", "rejected"}:
            return False
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            request = db.execute(
                """
                SELECT payload_hash, status, expires_at, tool_name,
                       notification_chat_id, notification_message_id
                FROM approval_requests WHERE request_id = ?
                """,
                (str(decision["request_id"]),),
            ).fetchone()
            now = time.time()
            if (
                request is None
                or request["tool_name"] == "approval_transport_test"
                or request["status"] != "pending"
                or request["expires_at"] <= now
                or request["payload_hash"] != str(decision["payload_hash"])
                or (
                    request["notification_message_id"] is not None
                    and (
                        request["notification_chat_id"] != str(decision["chat_id"])
                        or request["notification_message_id"] != str(decision["reply_to_message_id"])
                    )
                )
            ):
                if (
                    request is not None
                    and request["tool_name"] != "approval_transport_test"
                    and request["status"] == "pending"
                    and request["expires_at"] <= now
                ):
                    db.execute(
                        "UPDATE approval_requests SET status = 'expired' WHERE request_id = ? AND status = 'pending'",
                        (str(decision["request_id"]),),
                    )
                db.commit()
                return False
            cursor = db.execute(
                """
                INSERT OR IGNORE INTO approval_decisions
                (decision_key, request_id, payload_hash, decision, sender_id,
                 chat_id, reply_to_message_id, created_at, decision_source)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"{decision['chat_id']}:{decision['message_id']}",
                    str(decision["request_id"]), str(decision["payload_hash"]),
                    decision["decision"], str(decision["sender_id"]),
                    str(decision["chat_id"]), str(decision["reply_to_message_id"]),
                    now, str(decision.get("decision_source", "chatgpt_via_igor_bot")),
                ),
            )
            db.commit()
            return cursor.rowcount == 1
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def process_pending_approval_decisions(self) -> dict[str, int]:
        db = self._connect()
        accepted = rejected = ignored = 0
        try:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            rows = db.execute(
                "SELECT * FROM approval_decisions WHERE status = 'pending' ORDER BY id"
            ).fetchall()
            for item in rows:
                request = db.execute(
                    """
                    SELECT payload_hash, status, expires_at, tool_name,
                           notification_chat_id, notification_message_id
                    FROM approval_requests WHERE request_id = ?
                    """,
                    (item["request_id"],),
                ).fetchone()
                applied = False
                if (
                    request is not None
                    and request["tool_name"] != "approval_transport_test"
                    and request["status"] == "pending"
                    and request["expires_at"] > now
                    and request["payload_hash"] == item["payload_hash"]
                ):
                    if request["notification_message_id"] is None:
                        continue
                    if (
                        request["notification_chat_id"] != item["chat_id"]
                        or request["notification_message_id"] != item["reply_to_message_id"]
                    ):
                        db.execute(
                            "UPDATE approval_decisions SET status = 'ignored', processed_at = ? WHERE id = ? AND status = 'pending'",
                            (now, item["id"]),
                        )
                        ignored += 1
                        continue
                    cursor = db.execute(
                        """
                        UPDATE approval_requests SET status = ?, decided_at = ?, decision_source = ?
                        WHERE request_id = ? AND payload_hash = ?
                          AND status = 'pending' AND expires_at > ?
                        """,
                        (
                            item["decision"], now, item["decision_source"], item["request_id"],
                            item["payload_hash"], now,
                        ),
                    )
                    applied = cursor.rowcount == 1
                    if applied:
                        db.execute(
                            """
                            UPDATE telegram_outbox SET status = 'cancelled'
                            WHERE outbox_key LIKE ? AND status = 'pending'
                            """,
                            (f"chatgpt-approval:{item['request_id']}:%",),
                        )
                        db.execute(
                            """
                            UPDATE chatgpt_approval_decisions
                            SET status = 'cancelled', processed_at = ?
                            WHERE request_id = ? AND status = 'pending'
                            """,
                            (now, item["request_id"]),
                        )
                elif (
                    request is not None
                    and request["tool_name"] != "approval_transport_test"
                    and request["status"] == "pending"
                    and request["expires_at"] <= now
                ):
                    db.execute(
                        "UPDATE approval_requests SET status = 'expired' WHERE request_id = ? AND status = 'pending'",
                        (item["request_id"],),
                    )
                db.execute(
                    """
                    UPDATE approval_decisions SET status = ?, processed_at = ?
                    WHERE id = ? AND status = 'pending'
                    """,
                    ("accepted" if applied else "ignored", now, item["id"]),
                )
                if applied:
                    accepted += 1
                elif request is not None and request["status"] == "pending":
                    rejected += 1
                else:
                    ignored += 1
            db.commit()
            return {"accepted": accepted, "rejected": rejected, "ignored": ignored}
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def has_pending_approvals(self) -> bool:
        """Return whether any approval is still active, excluding retained history."""
        now = time.time()
        with self._connect() as db:
            db.execute(
                """
                UPDATE approval_requests SET status = 'expired'
                WHERE status = 'pending'
                  AND (
                    (tool_name != 'approval_transport_test' AND expires_at <= ?)
                    OR (tool_name = 'approval_transport_test' AND delivery_expires_at IS NOT NULL AND delivery_expires_at <= ?)
                  )
                """,
                (now, now),
            )
            db.execute(
                """
                UPDATE chatgpt_approval_decisions SET status = 'expired', processed_at = ?
                WHERE status = 'pending'
                  AND request_id IN (
                    SELECT request_id FROM approval_requests WHERE status = 'expired'
                  )
                """,
                (now,),
            )
            row = db.execute(
                "SELECT 1 FROM approval_requests WHERE status = 'pending' LIMIT 1"
            ).fetchone()
        return row is not None

    def pending_approvals(self, limit: int = 10) -> list[dict[str, Any]]:
        now = time.time()
        with self._connect() as db:
            db.execute(
                """
                UPDATE approval_requests SET status = 'expired'
                WHERE status = 'pending'
                  AND (
                    (tool_name != 'approval_transport_test' AND expires_at <= ?)
                    OR (tool_name = 'approval_transport_test' AND delivery_expires_at IS NOT NULL AND delivery_expires_at <= ?)
                  )
                """,
                (now, now),
            )
            db.execute(
                """
                UPDATE chatgpt_approval_decisions SET status = 'expired', processed_at = ?
                WHERE status = 'pending'
                  AND request_id IN (
                    SELECT request_id FROM approval_requests WHERE status = 'expired'
                  )
                """,
                (now,),
            )
            rows = db.execute(
                """
                SELECT request_id, mission_id, tool_name, details, payload_hash,
                       status, created_at, expires_at, delivery_expires_at, origin_chat_id, origin_message_id
                FROM approval_requests
                WHERE status IN ('pending', 'expired')
                ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            {
                "request_id": row["request_id"],
                "mission_id": row["mission_id"],
                "tool_name": row["tool_name"],
                "details": json.loads(row["details"]),
                "payload_hash": row["payload_hash"],
                "status": row["status"],
                "created_at": row["created_at"],
                "expires_at": row["expires_at"],
                "delivery_expires_at": row["delivery_expires_at"],
                "origin_chat_id": row["origin_chat_id"],
                "origin_message_id": row["origin_message_id"],
            }
            for row in rows
        ]

    def decide_approval(
        self, request_id: str, payload_hash: str, decision: str
    ) -> bool:
        if decision not in {"approved", "rejected"}:
            return False
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            request_kind = db.execute(
                "SELECT tool_name FROM approval_requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if request_kind is not None and request_kind["tool_name"] == "approval_transport_test":
                db.commit()
                return False
            queued = db.execute(
                """
                SELECT id, payload_hash, decision, created_at, chat_id, reply_to_message_id, decision_source
                FROM approval_decisions
                WHERE request_id = ? AND status = 'pending'
                ORDER BY created_at, id LIMIT 1
                """,
                (request_id,),
            ).fetchone()
            if queued is not None:
                pending_request = db.execute(
                    """
                    SELECT payload_hash, status, expires_at, tool_name,
                           notification_chat_id, notification_message_id
                    FROM approval_requests WHERE request_id = ?
                    """,
                    (request_id,),
                ).fetchone()
                if (
                    pending_request is not None
                    and pending_request["status"] == "pending"
                    and pending_request["expires_at"] > now
                    and pending_request["payload_hash"] == queued["payload_hash"]
                    and pending_request["notification_message_id"] is not None
                    and pending_request["notification_chat_id"] == queued["chat_id"]
                    and pending_request["notification_message_id"] == queued["reply_to_message_id"]
                ):
                    db.execute(
                        """
                        UPDATE approval_requests SET status = ?, decided_at = ?, decision_source = ?
                        WHERE request_id = ? AND status = 'pending'
                          AND payload_hash = ? AND expires_at > ?
                        """,
                        (
                            queued["decision"], queued["created_at"], queued["decision_source"],
                            request_id, queued["payload_hash"], now,
                        ),
                    )
                    db.execute(
                        """
                        UPDATE approval_decisions SET status = 'accepted', processed_at = ?
                        WHERE id = ? AND status = 'pending'
                        """,
                        (now, queued["id"]),
                    )
                    db.execute(
                        """
                        UPDATE telegram_outbox SET status = 'cancelled'
                        WHERE outbox_key LIKE ? AND status = 'pending'
                        """,
                        (f"chatgpt-approval:{request_id}:%",),
                    )
                    db.commit()
                    return False
                db.execute(
                    """
                    UPDATE approval_decisions SET status = 'ignored', processed_at = ?
                    WHERE id = ? AND status = 'pending'
                    """,
                    (now, queued["id"]),
                )

            row = db.execute(
                """
                SELECT payload_hash, status, expires_at, delivery_expires_at, tool_name
                FROM approval_requests WHERE request_id = ?
                """,
                (request_id,),
            ).fetchone()
            if (
                row is None
                or row["payload_hash"] != payload_hash
                or row["status"] != "pending"
                or row["expires_at"] <= now
            ):
                if row is not None and row["status"] == "pending" and row["expires_at"] <= now:
                    db.execute(
                        "UPDATE approval_requests SET status = 'expired' WHERE request_id = ? AND status = 'pending'",
                        (request_id,),
                    )
                db.commit()
                return False
            cursor = db.execute(
                """
                UPDATE approval_requests
                SET status = ?, decided_at = ?, decision_source = 'user'
                WHERE request_id = ? AND payload_hash = ? AND status = 'pending'
                """,
                (decision, now, request_id, payload_hash),
            )
            if cursor.rowcount == 1:
                db.execute(
                    """
                    UPDATE telegram_outbox SET status = 'cancelled'
                    WHERE outbox_key LIKE ? AND status = 'pending'
                    """,
                    (f"chatgpt-approval:{request_id}:%",),
                )
                db.execute(
                    """
                    UPDATE chatgpt_approval_decisions
                    SET status = 'cancelled', processed_at = ?
                    WHERE request_id = ? AND status = 'pending'
                    """,
                    (now, request_id),
                )
                db.execute(
                    """
                    INSERT OR IGNORE INTO approval_decisions
                    (decision_key, request_id, payload_hash, decision, sender_id,
                     chat_id, reply_to_message_id, created_at, status, processed_at,
                     decision_source)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'accepted', ?, 'user')
                    """,
                    (
                        f"user:{request_id}", request_id, payload_hash, decision,
                        "user", "firefox-extension", "extension", now, now,
                    ),
                )
            db.commit()
            return cursor.rowcount == 1
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def get_approval_request(self, request_id: str):
        with self._connect() as db:
            row = db.execute(
                """
                SELECT request_id, mission_id, tool_name, details, payload_hash,
                       status, created_at, expires_at, delivery_expires_at, decided_at, origin_chat_id, origin_message_id, decision_source
                FROM approval_requests WHERE request_id = ?
                """,
                (request_id,),
            ).fetchone()
            if row is None:
                return None
            status = row["status"]
            if (
                status == "pending"
                and (
                    (
                        row["tool_name"] == "approval_transport_test"
                        and row["delivery_expires_at"] is not None
                        and row["delivery_expires_at"] <= time.time()
                    )
                    or (
                        row["tool_name"] != "approval_transport_test"
                        and row["expires_at"] <= time.time()
                    )
                )
            ):
                db.execute(
                    "UPDATE approval_requests SET status = 'expired' WHERE request_id = ? AND status = 'pending'",
                    (request_id,),
                )
                status = "expired"
                db.execute(
                    """
                    UPDATE chatgpt_approval_decisions
                    SET status = 'expired', processed_at = ?
                    WHERE request_id = ? AND status = 'pending'
                    """,
                    (time.time(), request_id),
                )
            return {
                "request_id": row["request_id"],
                "mission_id": row["mission_id"],
                "tool_name": row["tool_name"],
                "details": json.loads(row["details"]),
                "payload_hash": row["payload_hash"],
                "status": status,
                "created_at": row["created_at"],
                "expires_at": row["expires_at"],
                "delivery_expires_at": row["delivery_expires_at"],
                "decided_at": row["decided_at"],
                "decision_source": row["decision_source"],
                "origin_chat_id": row["origin_chat_id"],
                "origin_message_id": row["origin_message_id"],
            }

    def expire_approval_request(self, request_id: str) -> bool:
        with self._connect() as db:
            now = time.time()
            cursor = db.execute(
                """
                UPDATE approval_requests SET status = 'expired'
                WHERE request_id = ? AND status = 'pending'
                """,
                (request_id,),
            )
            if cursor.rowcount == 1:
                db.execute(
                    """
                    UPDATE chatgpt_approval_decisions
                    SET status = 'expired', processed_at = ?
                    WHERE request_id = ? AND status = 'pending'
                    """,
                    (now, request_id),
                )
            return cursor.rowcount == 1

    def status_counts(self) -> dict[str, int]:
        """Return a read-only breakdown of queued events by transport status."""
        counts = {"pending": 0, "leased": 0, "other": 0, "total": 0}
        with self._connect() as db:
            rows = db.execute(
                "SELECT status, COUNT(*) AS total FROM events GROUP BY status"
            ).fetchall()
        for row in rows:
            status = row["status"]
            total = int(row["total"])
            counts["total"] += total
            if status in {"pending", "leased"}:
                counts[status] = total
            else:
                counts["other"] += total
        return counts

    def pending_count(self) -> int:
        # Backwards-compatible total count; includes leased rows.
        return self.status_counts()["total"]

    def diagnostic_snapshot(self) -> dict[str, Any]:
        """Return bounded, non-content diagnostics without mutating queue state."""
        queue = self.status_counts()
        with self._connect() as db:
            rows = db.execute(
                "SELECT stage, outcome, created_at FROM delivery_stage_log "
                "ORDER BY id DESC LIMIT 8"
            ).fetchall()
        return {
            "queue": queue,
            "recent_delivery_stages": [dict(row) for row in rows],
        }
