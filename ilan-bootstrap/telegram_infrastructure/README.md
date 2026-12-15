# Telegram infrastructure

This package is transport-independent infrastructure for handing inbound Telegram messages to Ilan. It does not poll Telegram, send Telegram messages, start the agent, or create a parallel model client.

- `TelegramEvent` schema v2 is the normalized handoff contract. It preserves `update_id`, update type, chat ID/type, message ID, sender ID, optional sender-chat/thread/reply identifiers, and text.
- `TelegramEvent.from_update(update, allowed_sender_id)` accepts only text-bearing `message` updates whose `message.from.id` matches the configured sender. Other update types, other senders, and non-text messages return `None`.
- `TelegramUpdateAdapter` adds the configured chat filter and returns an event only when both the chat ID and sender ID match. It has no Telegram network dependency and can be tested with plain Update dictionaries.
- Event deduplication remains based on `chat_id:message_id`; the Telegram `update_id` is retained separately for polling offset management.
- Schema v1 payloads remain readable so already queued local events can still be processed after the upgrade.
- `TelegramEventQueue` persists events in SQLite, deduplicates by event ID, atomically commits poll batches with the next Telegram update offset, and uses `BEGIN IMMEDIATE` plus lease tokens to make claims safe across workers.
- `TelegramEventWorker` processes one event per call and acknowledges only after the handler returns.
- `IlanMessageHandler` adapts the existing `AgentLoop.run(text)` interface. The caller injects the existing agent; no model or Relay client is created here.

Processing is intentionally **at least once**, not exactly once. Once a worker marks an event as `processing`, a crash or uncertain handler outcome is moved to `interrupted` for manual review rather than silently rerunning a model call. After confirming all workers have stopped, call `recover_interrupted()`; an operator must explicitly call `requeue_interrupted(event_id)` to retry a selected event. This avoids automatic duplicate inference at the cost of manual recovery.

The SQLite database may contain private message text. Keep it in a user-scoped local data directory, outside Git, and do not log event payloads. Telegram polling, token management, and the decision to enable this worker remain separate integration steps. This package does not send any Telegram messages.
