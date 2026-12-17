# Telegram Reply Watcher and Igor approvals

This is the Windows/Firefox side channel for Tower reply events and explicit Igor authorization. It is separate from Ilan's inbound Telegram runtime.

## Existing reply-trigger path

- The Windows bridge polls the configured Tower group and stores only matching reply-event metadata; message text is not copied into the trigger queue.
- SQLite commits matching events and Telegram's next update offset atomically, deduplicates by chat/message ID, and leases events until the extension confirms delivery.
- The Native Messaging Host exposes the durable queue to the Firefox extension.
- The extension sends the compact `[ILAN_TELEGRAM_REPLY_EVENT v1]` marker to the active ChatGPT conversation. It does not send Telegram messages on Ilan's behalf.

## Igor approval path

1. A gated Ilan tool pauses before performing its operation.
2. Ilan writes a pending request to the shared SQLite database with a unique request ID, mission ID, tool name, exact details, SHA-256 digest, and expiry.
3. Ilan's Telegram bot posts the request and exact decision commands in the configured Igor group. The message mentions Igor's bot and includes the request ID and digest. Ilan stores the Telegram message ID against that exact approval request.
4. Igor can reply to that notice with exactly one command:
   - `/ilan_approve@IlanForChatBot <request_id> <payload_sha256>`
   - `/ilan_reject@IlanForChatBot <request_id> <payload_sha256>`
5. The Telegram runtime accepts only the configured Igor bot sender ID in the configured group, an exact command addressed to Ilan's bot, and a reply to the matching notification message. It stores the decision in the shared SQLite inbox; it does not send the command to AgentLoop or interpret free-form text.
6. The Firefox extension's Native Messaging Host consumes that inbox and records the decision against the pending request. This path works independently of the ChatGPT trigger-delivery toggle and does not require an active ChatGPT tab.
7. The user can still explicitly **Approve** or **Reject** from the existing Firefox panel. Telegram and Firefox decisions use the same request ID, digest, expiry, and atomic first-valid-decision rule.
8. Ilan continues only after an approved decision. Rejection, expiry, a mismatched digest, invalid Telegram reply, or an unavailable approval path never authorizes the operation.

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

## Limits and verification

- Approval requests expire after five minutes by default. No response means no execution.
- The approval database is local to the Windows user profile and shared with WSL through DrvFS. It contains approval details, including patch previews, but no Telegram message text or bot token.
- The extension does not grant authorization by itself; the explicit decision is made by Igor through the popup.
- Automated tests cover the queue, request binding, native-host protocol, and extension source syntax. They do not prove that the target Firefox profile, Native Messaging registration, or live end-to-end approval flow is installed and working; that still requires a controlled local acceptance test.
