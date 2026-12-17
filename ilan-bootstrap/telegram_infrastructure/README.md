# Telegram infrastructure

This package provides the inbound Telegram transport and the durable handoff to Ilan. It does not start the agent, create a parallel model client, or send Telegram messages.

- `TelegramEvent` schema v2 is the normalized handoff contract. It preserves `update_id`, update type, chat ID/type, message ID, sender ID, optional sender-chat/thread/reply identifiers, and text.
- `TelegramUpdateAdapter` accepts only text-bearing messages from the configured sender and chat. It has no network dependency.
- `TelegramBotPoller` calls Telegram Bot API `getUpdates` using the saved SQLite offset. It validates the response, passes each update through the adapter, and atomically stores accepted events with the next offset using `commit_poll_batch`.
- Rejected updates still advance the offset, so messages from other senders/chats and unsupported update types do not block polling. Invalid batches and network/API failures do not advance the offset.
- Polling is one-shot via `poll_once()`. `TelegramRuntime` owns the polling and worker threads when started by `main.py`; the bot token is injected at runtime and must not be committed or logged.
- Event deduplication is based on `chat_id:message_id`; Telegram `update_id` is retained separately for polling offset management.
- Schema v1 payloads remain readable.
- `TelegramEventQueue` persists events in SQLite, deduplicates by event ID, atomically commits poll batches with the next Telegram update offset, and uses `BEGIN IMMEDIATE` plus lease tokens to make claims safe across workers.
- `TelegramEventWorker` processes one event per call and acknowledges only after the handler returns. `IlanMessageHandler` adapts the existing `AgentLoop.run(text)` interface; the caller injects the existing agent.
- `TelegramRuntime` polls continuously and stores accepted Igor messages in SQLite. It does not claim queued work until the authenticated Relay readiness check succeeds and the shared mission lock is available. CLI and Telegram missions therefore do not run concurrently through the same AgentLoop.

Processing is intentionally **at least once**, not exactly once. Once a worker marks an event as `processing`, a crash or uncertain handler outcome is moved to `interrupted` for manual review rather than silently rerunning a model call. After confirming all workers have stopped, call `recover_interrupted()`; an operator must explicitly call `requeue_interrupted(event_id)` to retry a selected event.

The SQLite database may contain private message text. Keep it in a user-scoped local data directory, outside Git, and do not log event payloads. `main.py` starts this runtime when `ILAN_TELEGRAM_BOT_TOKEN` is present. The Windows orchestrator retrieves that token from the `IlanTelegramReceiver` / `ILAN_BOT_TOKEN` Windows credential and forwards it to WSL for the process lifetime. This package receives messages only; it does not send Telegram replies.
