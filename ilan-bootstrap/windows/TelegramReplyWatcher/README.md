# Telegram Reply Watcher and Igor approvals

This is the existing Tower-side Firefox extension and Windows Native Messaging bridge. It is separate from Ilan's own Telegram intake runtime.

## Components

- Tower bot polling runs in the Windows Bridge and stores compact reply-event metadata in SQLite. Message text is deliberately not copied into the trigger.
- The Firefox extension leases those events and delivers the existing `ILAN_TELEGRAM_REPLY_EVENT v1` marker to the active ChatGPT conversation.
- The extension also displays pending Igor approval requests in its popup. This approval panel works independently of the Telegram trigger-delivery toggle.

## Install / configure

1. Configure the Tower bot token with `set_bot_token.ps1`.
2. Install the Native Messaging host with `install_native_host.ps1`, passing the Windows Python executable if it is not on PATH.
3. Load `firefox-extension/manifest.json` as a temporary or signed Firefox add-on.
4. Open the extension popup, start **Tower intake**, and enable **ChatGPT delivery** when the ChatGPT conversation is ready.

The Native Host reads the existing Relay DPAPI secret at approval time. The Relay token is not written to the Native Host configuration.

## Igor approval contract

- Protected tools request approval through the authenticated Windows Relay.
- Each request includes the exact tool name, operation, JSON arguments, a unique request ID, and a SHA-256 digest over the complete approval payload.
- The extension presents the request and its arguments. Igor must explicitly click **Approve** or **Reject**.
- The extension returns the request ID, digest, and decision through Native Messaging to the authenticated Relay.
- The Relay accepts one decision only, only while the request is pending, and only when the digest matches.
- Requests expire after five minutes by default. A Relay restart discards pending requests. Missing, expired, mismatched, or unavailable approval state fails closed; the tool is not executed.

The current protected operations are `apply_patch` and `run_tests`. Reading and listing workspace files do not require approval.

## Operational boundary

This code does not install or activate Ilan's Runtime, start the Relay, or change the current Telegram Runtime lifecycle. The live Firefox installation and full end-to-end approval round trip still require a controlled manual acceptance test after CI passes.
