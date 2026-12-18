# Telegram Reply Watcher and Igor approvals

This is the Windows/Firefox side channel for Tower reply events and explicit Igor authorization. It is separate from Ilan's inbound Telegram runtime.

## Existing reply-trigger path

- The Windows bridge polls the configured Tower group and stores only matching reply-event metadata; message text is not copied into the trigger queue.
- SQLite commits matching events and Telegram's next update offset atomically, deduplicates by chat/message ID, and leases events until ChatGPT has completed an assistant response to the exact trigger.
- The Native Messaging Host exposes the durable queue to the Firefox extension.
- The extension sends the compact `[ILAN_TELEGRAM_REPLY_EVENT v1]` marker to the active ChatGPT conversation. It does not send Telegram messages on Ilan's behalf.
- The watcher captures replies to the configured Igor bot and stores only matching reply metadata; approval-header echoes are filtered so they cannot create a duplicate trigger.
- When an approval request is created, the request record and its complete ChatGPT packet event are committed together in the shared SQLite database. This happens before the Telegram notifier starts sending the approval header/details/prompt, so ChatGPT delivery and the Firefox approval panel are independent routes from the outset.
- The packet includes mission, tool, exact details/arguments, SHA-256 digest, expiry, Igor origin, and the current Telegram binding state. Header and final-prompt IDs are added as the notifier sends them. If ChatGPT decides before the final prompt exists, the request-bound decision is held durably and converted to a Telegram reply only after the final prompt is bound.
- Generic Telegram replies remain metadata-only and cannot produce an approval-decision marker. The Firefox panel records its own display receipt; ChatGPT records a separate receipt only after an assistant response is observed. One route's receipt or failure does not acknowledge the other route.

## Igor approval path

1. A gated Ilan tool pauses before performing its operation.
2. Ilan writes a pending request to the shared SQLite database with a unique request ID, mission ID, tool name, exact details, SHA-256 digest, and expiry.
3. At the same time as the pending request becomes visible to Firefox, the complete approval packet is durably queued for ChatGPT. The ChatGPT route does not wait for Telegram notification delivery or the final prompt ID.
4. Ilan's Telegram bot posts one approval header as a Telegram Reply to the original Igor Bot tool-request message. Detail chunks and the final decision prompt are threaded under the Ilan header/preceding detail message. The watcher filters this approval-header echo because its authoritative packet event already exists. Header and final-prompt IDs are bound as they are sent. A ChatGPT decision that arrives early waits in SQLite until the final prompt is available. A decision relayed back through Igor Bot must reply to that exact final prompt with exactly one command:
   - `/ilan_approve@IlanForChatBot <request_id> <payload_sha256>`
   - `/ilan_reject@IlanForChatBot <request_id> <payload_sha256>`
5. ChatGPT receives the packet first and evaluates the exact tool request. Its response is not itself execution authorization. The extension delivery remains independent and has its own display receipt; ChatGPT's delivery receipt is recorded only after its assistant response is observed.
6. After evaluating the packet (and cross-checking Telegram bindings when available), ChatGPT may append a strict `[ILAN_APPROVAL_DECISION v1]` final-line marker. The Firefox content script accepts the marker only from a newly completed assistant response, validates its exact shape, and passes request ID, digest, and decision to the Native Messaging Host. If the final Telegram prompt is not yet bound, the decision is stored pending and is not lost.
7. The Native Messaging Host accepts only a still-pending request with the matching digest and a bound final Ilan prompt message. It queues the exact `/ilan_approve` or `/ilan_reject` command in SQLite. The Tower Reply Watcher sends that command using Igor Bot as a Telegram Reply to the final Ilan approval prompt; Ilan's existing Telegram parser then validates and records the decision. Delivery is retried while queued; duplicate commands cannot authorize a request after its first decision.
8. The Firefox Approve/Reject controls remain an independent fallback decision path and can win the first-valid-decision race if explicitly used.
9. Telegram and Firefox decisions use the same request ID, digest, expiry, and atomic first-valid-decision rule. Ilan continues only after an approved decision. Rejection, expiry, a mismatched digest, invalid Telegram reply, or an unavailable approval path never authorizes the operation. Expired requests remain visible in Firefox as read-only history. If the approval expires without a decision, the original inbound Telegram event is retained as interrupted for explicit review; it is not ACKed and deleted.

Telegram Bot-to-Bot Communication Mode must be enabled in BotFather for both participating bots. The Igor bot must be able to receive group messages from other bots (for example, by being a group administrator); its reply must explicitly address Ilan's bot. The approval panel remains independent of the reply-trigger delivery toggle. Approval decisions are never inferred from free-form chat or model text.

## Setup

The supported Windows launcher, `windows/IlanOrchestrator.ps1`, creates the shared database directory, converts its Windows path with `wslpath`, and passes `ILAN_APPROVAL_DB` into WSL through `WSLENV`. The Native Messaging Host uses the corresponding `%LOCALAPPDATA%\Ilan\TelegramReplyWatcher\events.sqlite3` path.

For a new installation:

1. Run `set_bot_token.ps1` once to store the Tower bot token with Windows DPAPI.
2. Run `install_native_host.ps1` with the intended Windows Python executable.
3. In Firefox, open `about:debugging#/runtime/this-firefox`, choose **Load Temporary Add-on**, and select `firefox-extension/manifest.json`.
4. Open the extension popup. Start **Tower intake** and enable **ChatGPT** trigger delivery as needed.
5. Open **Igor approvals** whenever the extension badge indicates a pending request.

For an existing working installation, rerun `install_native_host.ps1` to refresh the copied Native Host code. If `-PythonPath` is omitted, the installer reuses the interpreter recorded in the existing config. This refreshes the host script, config, manifest, and registry entry but does not touch the DPAPI bot-token file or SQLite database. Do not delete or recreate either local data file. Reload the existing temporary Firefox add-on from the same `firefox-extension/manifest.json` path so the updated popup and background scripts are loaded; do not create a second profile or new extension identity.



## Complete approval packet delivery and Poller diagnostics

- The approval packet is fetched only through the existing Native Messaging Host path; no parallel extension transport or separate message-body queue is introduced.
- The packet event is created atomically with the approval request and includes the exact origin plus an explicit `bindings_pending` state. The payload is request data, never authorization; the digest binds mission, tool, and exact details.
- Telegram header/final-prompt bindings are filled in as the notifier sends them. ChatGPT decisions received before the final prompt ID exists are held in a separate durable pending-decision record and are materialized into the Telegram outbox only after the prompt is bound.
- The Firefox popup records an `extension_displayed` receipt. The queue records an `assistant_response_observed` receipt for ChatGPT only after the assistant has completed a response following the exact trigger. Merely inserting the user-side trigger message is not sufficient to ACK the event.
- If ChatGPT has not responded, the trigger remains in the queue and is retried after its lease expires without inserting a duplicate user message. The lease is long enough for the bounded assistant-response wait.
- Poller logs distinguish HTTP status failures from network URLError failures and include a short sanitized reason. The bot token and request URL are not logged.
- After syncing this branch, refresh the installed Native Host and reload the existing temporary Firefox add-on before the controlled acceptance test. Preserve the existing DPAPI token and SQLite database.

## Limits and verification

- Approval requests expire after five minutes by default. No response means no execution; the expired request remains visible as read-only history, and the original inbound Telegram event is retained for explicit review rather than deleted.
- The approval database is local to the Windows user profile and shared with WSL through DrvFS. It contains approval details, including patch previews, but no Telegram message text or bot token.
- The extension does not grant authorization by itself; it relays a strict ChatGPT decision marker through a digest-bound Native Host outbox, and separately transports the user's explicit decision. The ChatGPT marker path requires the active ChatGPT conversation and both Tower intake and Trigger delivery to be enabled.
- Automated tests cover the queue, request binding, native-host protocol, and extension source syntax. They do not prove that the target Firefox profile, Native Messaging registration, or live end-to-end approval flow is installed and working; that still requires a controlled local acceptance test.


## Controlled NO-OP acceptance

The NO-OP launcher now requires the numeric message ID of the original Igor Bot request in the configured group. Supply it as `-OriginMessageId <message_id>`. The test binds the generated approval to that origin and Ilan's first approval header must be posted as a Reply to it. Without this origin ID, the test refuses to start. This does not itself start Tower intake or ChatGPT Trigger delivery; those must be enabled deliberately for the controlled acceptance window. The test still has no Worker or operational tool available.
