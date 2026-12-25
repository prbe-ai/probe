"""Claude sub-agents' chats, sent beside the chat that started them (`subagents.py`; the rules: DESIGN.md)."""

from .subagents import is_sending as is_sending
from .subagents import note_chat_pass as note_chat_pass
from .subagents import poke as poke
from .subagents import watch_sending as watch_sending
