"""Transport-independent Telegram event infrastructure for Ilan."""

from .adapter import TelegramUpdateAdapter
from .events import TelegramEvent
from .queue import TelegramEventQueue
from .worker import TelegramEventWorker, IlanMessageHandler

__all__ = [
    "TelegramEvent",
    "TelegramUpdateAdapter",
    "TelegramEventQueue",
    "TelegramEventWorker",
    "IlanMessageHandler",
]
