from __future__ import annotations

import json
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class TelegramApprovalNotifier:
    """Send an approval notice to the shared Igor group through Ilan's bot."""

    def __init__(
        self,
        *,
        token: str,
        chat_id: int | str,
        ilan_bot_username: str = "IlanForChatBot",
        igor_bot_username: str = "TowerForIgorBot",
        transport=None,
    ) -> None:
        if not token or not str(chat_id):
            raise ValueError("Telegram token and approval chat are required")
        self.token = token
        self.chat_id = str(chat_id)
        self.ilan_bot_username = ilan_bot_username.lstrip("@")
        self.igor_bot_username = igor_bot_username.lstrip("@")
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

    def __call__(self, approval: dict) -> dict[str, str]:
        details = json.dumps(approval["details"], ensure_ascii=False, sort_keys=True)
        text = (
            f"@{self.igor_bot_username}\n"
            "ILAN APPROVAL REQUEST\n"
            f"Mission: {approval['mission_id']}\n"
            f"Tool: {approval['tool_name']}\n"
            f"Request ID: {approval['request_id']}\n"
            f"Payload SHA256: {approval['payload_hash']}\n"
            f"Details: {details}\n\n"
            "Reply to this exact message with one command:\n"
            f"/ilan_approve@{self.ilan_bot_username} {approval['request_id']} {approval['payload_hash']}\n"
            f"/ilan_reject@{self.ilan_bot_username} {approval['request_id']} {approval['payload_hash']}"
        )
        if len(text) > 4000:
            raise ValueError("Approval details exceed Telegram's single-message limit")
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        data = urlencode({
            "chat_id": self.chat_id,
            "text": text,
            "disable_web_page_preview": "true",
        }).encode("utf-8")
        raw = self.transport(url, data, 10)
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            description = payload.get("description", "Telegram sendMessage failed") if isinstance(payload, dict) else "invalid response"
            raise RuntimeError(description)
        message = payload.get("result")
        if not isinstance(message, dict) or message.get("message_id") is None:
            raise RuntimeError("Telegram approval notification returned no message ID")
        return {"chat_id": self.chat_id, "message_id": str(message["message_id"])}
