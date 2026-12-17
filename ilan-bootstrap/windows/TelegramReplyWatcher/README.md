# Telegram Reply Watcher and Igor approvals

This is the Windows/Firefox side channel for Tower reply events and explicit Igor authorization. It is separate from Ilan's inbound Telegram runtime.

## Existing reply-trigger path

- The Windows bridge polls the configured Tower group and stores only matching reply-event metadata; message text is not copied into the trigger queue.
- SQLite commits matching events and Telegram's next update offset atomically, deduplicates by chat/message ID, and leases events until the extension confirms delivery.
- The Native Messaging Host exposes the durable queue to the Firefox extension.
- The extension sends the compact `[ILAN_TELEGRAM_REPLY_EVENT v1]` marker to the active ChatGPT conversation. It does not send Telegram messages on Ilan's behalf.

## Igor approval path

1. A gated Ilan tool pauses before performing its operation.
2. Ilan writes a pending request to the same SQLite database with a unique request ID, mission ID, tool name, exact details, and an expiry.
3. The extension shows the request in the **Igor approvals** panel and displays a badge while requests are waiting.
4. Igor reviews the operation and explicitly clicks **Approve** or **Reject**.
5. The Native Messaging Host records only the first valid decision. The request ID and SHA-256 digest bind that decision to the exact mission, tool, and details.
6. Ilan continues only after an approved decision for that request. Rejection, expiry, a mismatched digest, or an unavailable channel fails closed.

The approval panel is independent of the reply-trigger delivery toggle. Approval decisions are never inferred from free-form ChatGPT text.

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
