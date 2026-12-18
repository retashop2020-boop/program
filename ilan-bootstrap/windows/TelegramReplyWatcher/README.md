# Telegram Reply Watcher and Igor approvals

This is the Windows/Firefox side channel for Tower reply events and explicit Igor authorization. It is separate from Ilan's inbound Telegram runtime.

## Existing reply-trigger path

- The Windows bridge polls the configured Tower group and stores only matching reply-event metadata; message text is not copied into the trigger queue.
- SQLite commits matching events and Telegram's next update offset atomically, deduplicates by chat/message ID, and leases events until the extension confirms delivery.
- The Native Messaging Host exposes the durable queue to the Firefox extension.
- The extension sends the compact `[ILAN_TELEGRAM_REPLY_EVENT v1]` marker to the active ChatGPT conversation. It does not send Telegram messages on Ilan's behalf.
- The watcher captures any group message that is a reply to the configured Igor bot message, including an Ilan Bot approval header. The generic event queue stores only chat/message IDs, sender ID, and an approval-candidate flag; it never stores Telegram message text.
- For an approval candidate, the Native Host resolves the complete packet from the shared SQLite approval record using the exact group ID, Igor origin message ID, and Ilan header message ID. The packet includes mission, tool, exact details/arguments, SHA-256 digest, expiry, origin binding, header message ID, final prompt message ID, and the explicit command shapes.
- The notifier binds the header message ID immediately after sending it, then binds the final prompt ID after all detail chunks and the final prompt are sent. The extension waits for the complete packet; incomplete packets are retried, while unmatched candidates are acknowledged without being delivered as approvals.
- The Native Host recomputes the canonical payload digest before returning the packet. Generic Telegram replies remain metadata-only and cannot produce an approval-decision marker. ChatGPT receives the complete packet in one trigger and can cross-check the bound Telegram header/final-prompt IDs with its authorized Telegram reader.

## Igor approval path

1. A gated Ilan tool pauses before performing its operation.
2. Ilan writes a pending request to the shared SQLite database with a unique request ID, mission ID, tool name, exact details, SHA-256 digest, and expiry.
3. Ilan's Telegram bot posts one approval header as a Telegram Reply to the original Igor Bot tool-request message. Detail chunks and the final decision prompt are threaded under the Ilan header/preceding detail message, so Tower intake creates only one ChatGPT trigger for this approval. The final prompt message ID is stored separately for binding the eventual decision.
4. The Tower Reply Watcher captures the Ilan Bot reply to the original Igor Bot message and delivers a metadata-only trigger to ChatGPT. ChatGPT inspects that exact Telegram message through its authorized Telegram-reading integration. A decision relayed back through Igor Bot must reply to the exact final Ilan approval prompt with exactly one command:
   - `/ilan_approve@IlanForChatBot <request_id> <payload_sha256>`
   - `/ilan_reject@IlanForChatBot <request_id> <payload_sha256>`
5. The Ilan Telegram runtime accepts only the configured Igor bot sender ID in the configured group, an exact command addressed to Ilan's bot, and a reply to the matching final approval prompt. It stores the decision in the shared SQLite inbox; it does not send the command to AgentLoop or interpret free-form text.
6. After ChatGPT inspects the exact Telegram request, it appends a strict `[ILAN_APPROVAL_DECISION v1]` final-line marker. The Firefox content script accepts the marker only from a newly completed assistant response, validates its exact shape, and passes request ID, digest, and decision to the Native Messaging Host.
7. The Native Messaging Host accepts only a still-pending request with the matching digest and a bound final Ilan prompt message. It queues the exact `/ilan_approve` or `/ilan_reject` command in SQLite. The Tower Reply Watcher sends that command using Igor Bot as a Telegram Reply to the final Ilan approval prompt; Ilan's existing Telegram parser then validates and records the decision. Delivery is retried while queued; duplicate commands cannot authorize a request after its first decision.
8. The user's Firefox Approve/Reject controls remain a separate, direct decision path and can win the race if their valid decision is recorded first.
9. Telegram and Firefox decisions use the same request ID, digest, expiry, and atomic first-valid-decision rule. Ilan continues only after an approved decision. Rejection, expiry, a mismatched digest, invalid Telegram reply, or an unavailable approval path never authorizes the operation.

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
- A packet is returned only when the pending request matches the exact origin chat/message, the Ilan header message ID, the final prompt message ID, and the recomputed SHA-256 digest. The packet is request data, never authorization.
- If the header arrives before the notifier has finished posting the details and final prompt, the event remains retryable until the final prompt is bound. If notification fails, the incomplete header binding is cleared so it cannot become an approval packet.
- Poller logs distinguish HTTP status failures from network URLError failures and include a short sanitized reason. The bot token and request URL are not logged.
- After syncing this branch, refresh the installed Native Host and reload the existing temporary Firefox add-on before the controlled acceptance test. Preserve the existing DPAPI token and SQLite database.

## Limits and verification

- Approval requests expire after five minutes by default. No response means no execution.
- The approval database is local to the Windows user profile and shared with WSL through DrvFS. It contains approval details, including patch previews, but no Telegram message text or bot token.
- The extension does not grant authorization by itself; it relays a strict ChatGPT decision marker through a digest-bound Native Host outbox, and separately transports the user's explicit decision. The ChatGPT marker path requires the active ChatGPT conversation and both Tower intake and Trigger delivery to be enabled.
- Automated tests cover the queue, request binding, native-host protocol, and extension source syntax. They do not prove that the target Firefox profile, Native Messaging registration, or live end-to-end approval flow is installed and working; that still requires a controlled local acceptance test.


## Controlled NO-OP acceptance

The NO-OP launcher now requires the numeric message ID of the original Igor Bot request in the configured group. Supply it as `-OriginMessageId <message_id>`. The test binds the generated approval to that origin and Ilan's first approval header must be posted as a Reply to it. Without this origin ID, the test refuses to start. This does not itself start Tower intake or ChatGPT Trigger delivery; those must be enabled deliberately for the controlled acceptance window. The test still has no Worker or operational tool available.
