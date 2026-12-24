"""Which of the person's prompts a line follows: the turn number the agent is told beside an id."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from ..pinned import open_transcript
from .queued_prompts import is_waiting_prompt

#: Where a session's state keeps how far its prompts were counted: `{"stream", "at", "turns"}`.
TURNS_STATE = "hidden_turns"
#: A picture's block, and where an agent's line keeps its blocks.
_PICTURE_TYPES = frozenset({"image", "input_image", "image_url", "media"})
_CONTENT_KEYS = ("payload", "message", "content", "input")


def find_turns(state: dict, path: Path, starts: Iterable[int], sanitize: Callable[[Any], Any]) -> dict[int, int]:
    """The turn of each line starting at `starts`, counted on from where the last call stopped (from the file's
    start the first time: only a chat that had something hidden is ever read for it)."""
    from ..journal.media.media import MAX_SOURCE_LINE  # noqa: PLC0415 -- the journal imports this folder

    wanted = set(starts)
    first, last = min(wanted), max(wanted)
    saved = state.get(TURNS_STATE)
    at, turns = 0, 0
    if isinstance(saved, dict) and saved.get("stream") == state.get("stream_id") and saved["at"] <= first:
        at, turns = saved["at"], saved["turns"]
    found: dict[int, int] = {}
    with open_transcript(path) as handle:
        handle.seek(at)
        while at <= last and (raw := handle.readline(MAX_SOURCE_LINE + 1)):
            turns += _is_prompt(raw, sanitize)
            if at in wanted:
                # A prompt in the queue: the turn it opens. So is what comes before the first prompt.
                found[at] = turns + 1 if is_waiting_prompt(raw) else max(turns, 1)
            at += len(raw)
    state[TURNS_STATE] = {"stream": state.get("stream_id"), "at": at, "turns": turns}
    return found


def _is_prompt(raw: bytes, sanitize: Callable[[Any], Any]) -> bool:
    try:
        line = json.loads(raw)
        if not isinstance(line, dict) or line.get("isMeta") is True or line.get("isSidechain") is True:
            return False  # written by the agent's own program, or by a helper agent
        events = sanitize(line)
        return any(map(_is_prompt_event, events if isinstance(events, list) else [events]))
    except ImportError:
        raise  # no fragment builder: no number, rather than a wrong one
    except Exception:  # noqa: BLE001 -- a line that does not read is no prompt (`stage` drops it too)
        return False


def _is_prompt_event(event: Any) -> bool:
    from ..atif_fragment import Kind, PieceType, fragment  # noqa: PLC0415 -- the journal loads without the builder

    if not isinstance(event, dict):
        return False
    told = fragment({"line_no": 0, "raw": event})
    parts = told.get("parts") or []
    if told.get("kind") != Kind.USER.value or told.get("compaction") or any(
            part["type"] == PieceType.TOOL_RESULT.value for part in parts):
        return False
    return bool(told.get("message") or parts) or _has_picture(event)


def _has_picture(value: Any) -> bool:
    """A prompt of pictures alone has nothing the fragment builder keeps: found in the event's own content."""
    if isinstance(value, dict):
        return value.get("type") in _PICTURE_TYPES or any(_has_picture(value.get(key)) for key in _CONTENT_KEYS)
    return isinstance(value, list) and any(map(_has_picture, value))
