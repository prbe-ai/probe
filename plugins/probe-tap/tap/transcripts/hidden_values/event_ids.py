"""What a hidden event is called: a key made from the event itself, and the short id a person types for it.

Never its turn or its place: those are counted again when a chat is sent from its start, and would then name another
event, maybe one with a real key.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Mapping

#: A line with one of these is told apart from every other, and is the same line wherever it is sent again.
_OWN_FIELDS = ("uuid", "timestamp", "time", "created_at")
#: Every id starts with it, so no id reads as a turn number.
ID_PREFIX = "k"
_ID_CHARS = 6


def make_event_key(raw: bytes, digest: str, index: int, stream: str, line_no: int) -> str:
    """The key of event `index` of the line `raw`. A line that says the same as another and has nothing of its own is
    named by its stream and place too: sent again in a new stream, it is a new event."""
    parts = [digest, str(index)]
    if not has_own_field(raw):
        parts += [stream, str(line_no)]
    return hashlib.sha256(":".join(parts).encode()).hexdigest()


def has_own_field(raw: bytes) -> bool:
    """Is the line told apart from every other by itself?"""
    try:
        line = json.loads(raw)
    except (ValueError, RecursionError):
        return False
    return isinstance(line, dict) and any(line.get(name) for name in _OWN_FIELDS)


def make_short_id(key: str, taken: Mapping[str, str]) -> str:
    """The key's id, one letter longer for each that another key has in `taken` (key by id)."""
    text = ID_PREFIX + base64.b32encode(bytes.fromhex(key)).decode().rstrip("=").lower()
    for length in range(_ID_CHARS, len(text)):
        if taken.get(text[:length], key) == key:
            return text[:length]
    return text
