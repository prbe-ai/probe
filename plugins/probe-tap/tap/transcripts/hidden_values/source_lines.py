"""A saved event's line in the chat's own file: known by what it says, and found again after the file was rewritten."""

from __future__ import annotations

import hashlib
from pathlib import Path

from ..line_identity import get_canonical_digest
from ..pinned import open_transcript


def get_line_digest(raw: bytes) -> str:
    """The line's identity, the same after a harness migrated the file (`line_identity`)."""
    return get_canonical_digest(raw) or hashlib.sha256(raw).hexdigest()


def find_source_line(path: Path | str, at: int, digest: str) -> tuple[int, bytes] | None:
    """The line `digest` names and the byte it starts at: at `at`, else wherever the file has it now. None: gone."""
    from ..journal.media.media import MAX_SOURCE_LINE  # noqa: PLC0415 -- the journal imports this folder

    try:
        with open_transcript(path) as handle:
            handle.seek(at)
            raw = handle.readline(MAX_SOURCE_LINE + 1)
            if raw and get_line_digest(raw) == digest:
                return at, raw
            handle.seek(0)
            start = 0
            while raw := handle.readline(MAX_SOURCE_LINE + 1):
                if get_line_digest(raw) == digest:
                    return start, raw
                start += len(raw)
    except OSError:
        pass
    return None
