"""Whose agent is told what a chat hid: its own, or for a helper agent's chat the person's chat that started it."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

#: A helper may start helpers: how far up is followed.
_MAX_DEPTH = 16


def find_root_chat(session_id: str, path: Path, source: str, find_path: Callable[[str], Path | None]) -> str:
    """`find_path`: a chat's file, None when this uploader does not know it (then the walk ends there)."""
    from ..session_identity import read_spawning_session  # noqa: PLC0415 -- it imports the journal, which imports this folder

    chat, file = session_id, path
    for _ in range(_MAX_DEPTH):
        parent = read_spawning_session(file, source)
        if parent is None or parent == chat:
            break
        chat, found = parent, find_path(parent)
        if found is None:
            break
        file = found
    return chat
