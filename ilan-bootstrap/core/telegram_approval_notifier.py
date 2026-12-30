from __future__ import annotations

import json
from urllib.parse import urlencode
from urllib.error import URLError
from urllib.request import Request, urlopen


class TelegramSendOutcomeUnknown(TimeoutError):
    """The request timed out; Telegram may or may not have accepted the message."""


class TelegramApprovalNotifier:
    """Send an approval notice to the shared Igor group through Ilan's bot."""

    def __init__(
        self,
        *,
        token: str,
        chat_id: int | str,
        ilan_bot_username: str = "IlanForChatBot",
        igor_bot_username: str = "IgorForChatBot",
        transport=None,
        request_timeout_seconds: float = 30,
    ) -> None:
        if not token or not str(chat_id):
            raise ValueError("Telegram token and approval chat are required")
        self.token = token
        self.chat_id = str(chat_id)
        self.ilan_bot_username = ilan_bot_username.lstrip("@")
        self.igor_bot_username = igor_bot_username.lstrip("@")
        if request_timeout_seconds <= 0:
            raise ValueError("Telegram request timeout must be positive")
        self.request_timeout_seconds = request_timeout_seconds
        self.transport = transport or self._http_transport

    @staticmethod
    def _http_transport(url: str, data: bytes, timeout: int) -> bytes:
        request = Request(
            url,
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urlopen(request, timeout=timeout) as response:
            return response.read()

    def _send(self, text: str, reply_to_message_id: str | None = None) -> str:
        if len(text) > 4000:
            raise ValueError("Telegram approval message exceeds the API message limit")
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        data = urlencode({
            "chat_id": self.chat_id,
            "text": text,
            "disable_web_page_preview": "true",
            **({"reply_to_message_id": str(reply_to_message_id)} if reply_to_message_id else {}),
        }).encode("utf-8")
        try:
            raw = self.transport(url, data, self.request_timeout_seconds)
        except (TimeoutError, URLError) as exc:
            reason = exc.reason if isinstance(exc, URLError) else exc
            if isinstance(reason, TimeoutError):
                raise TelegramSendOutcomeUnknown(
                    "Telegram sendMessage timed out; delivery outcome is unknown; "
                    "do not retry automatically"
                ) from exc
            raise
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            description = payload.get("description", "Telegram sendMessage failed") if isinstance(payload, dict) else "invalid response"
            raise RuntimeError(description)
        message = payload.get("result")
        if not isinstance(message, dict) or message.get("message_id") is None:
            raise RuntimeError("Telegram approval notification returned no message ID")
        return str(message["message_id"])

    def __call__(self, approval: dict) -> dict[str, str]:
        details = json.dumps(approval["details"], ensure_ascii=False, sort_keys=True)
        header = (
            f"@{self.igor_bot_username}\n"
            "ILAN APPROVAL REQUEST\n"
            f"Mission: {approval['mission_id']}\n"
            f"Tool: {approval['tool_name']}\n"
            f"Request ID: {approval['request_id']}\n"
            f"Payload SHA256: {approval['payload_hash']}\n"
            "Operation details follow:"
        )
        origin_chat_id = approval.get("origin_chat_id")
        origin_message_id = approval.get("origin_message_id")
        if bool(origin_chat_id) != bool(origin_message_id):
            raise ValueError("Approval origin chat and message IDs must be provided together")
        if origin_chat_id and str(origin_chat_id) != self.chat_id:
            raise ValueError("Approval origin chat does not match the configured Telegram group")
        header_message_id = self._send(
            header, reply_to_message_id=origin_message_id
        )
        on_header_sent = approval.get("on_header_sent")
        if callable(on_header_sent) and not on_header_sent(
            self.chat_id, header_message_id
        ):
            raise RuntimeError("Telegram approval header could not be bound to its request")
        thread_message_id = header_message_id
        for offset in range(0, len(details), 3000):
            part = details[offset:offset + 3000]
            thread_message_id = self._send(
                f"Details ({offset + 1}-{offset + len(part)}):\n{part}",
                reply_to_message_id=thread_message_id,
            )
        prompt = (
            "Reply to this message with exactly one command:\n"
            f"/ilan_approve@{self.ilan_bot_username} {approval['request_id']} {approval['payload_hash']}\n"
            f"/ilan_reject@{self.ilan_bot_username} {approval['request_id']} {approval['payload_hash']}"
        )
        message_id = self._send(prompt, reply_to_message_id=thread_message_id)
        return {
            "chat_id": self.chat_id,
            "message_id": message_id,
            "header_message_id": header_message_id,
        }
