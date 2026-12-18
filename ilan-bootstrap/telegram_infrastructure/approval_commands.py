from __future__ import annotations

import re


class TelegramApprovalCommandParser:
    """Accept only exact ChatGPT decisions relayed by Igor Bot, replying to a specific Ilan approval prompt."""

    def __init__(
        self,
        *,
        allowed_sender_id: int | str,
        allowed_chat_id: int | str,
        ilan_bot_username: str = "IlanForChatBot",
    ) -> None:
        username = ilan_bot_username.lstrip("@")
        if not username or not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
            raise ValueError("A valid Ilan bot username is required")
        self.allowed_sender_id = str(allowed_sender_id)
        self.allowed_chat_id = str(allowed_chat_id)
        self.pattern = re.compile(
            rf"^/(ilan_approve|ilan_reject)@{re.escape(username)}"
            rf"\s+([0-9a-f]{{32}})\s+([0-9a-f]{{64}})\s*$",
            re.IGNORECASE,
        )

    def parse(self, event):
        text = event.text.strip()
        if not text.startswith(("/ilan_approve", "/ilan_reject")):
            return None
        if (
            str(event.sender_id) != self.allowed_sender_id
            or str(event.chat_id) != self.allowed_chat_id
            or not event.reply_to_message_id
        ):
            return {"recognized": True, "valid": False}
        match = self.pattern.fullmatch(text)
        if match is None:
            return {"recognized": True, "valid": False}
        return {
            "recognized": True,
            "valid": True,
            "decision": "approved" if match.group(1).lower() == "ilan_approve" else "rejected",
            "request_id": match.group(2).lower(),
            "payload_hash": match.group(3).lower(),
            "sender_id": str(event.sender_id),
            "decision_source": "chatgpt_via_igor_bot",
            "chat_id": str(event.chat_id),
            "reply_to_message_id": str(event.reply_to_message_id),
            "message_id": str(event.message_id),
        }
