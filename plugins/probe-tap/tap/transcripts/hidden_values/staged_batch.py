"""What a batch about to be saved had hidden: compared before and after the scrub, and recorded without the values."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from ..pinned import open_transcript
from .event_ids import has_own_field, make_event_key
from .hidden_values import HiddenValue, load_hidden_record, save_hidden_values
from .queued_prompts import QueuedPrompts
from .source_lines import get_line_digest
from .turns import find_turns

#: What the scrub leaves in a value's place (`credential_scan.redact`).
_MARKER = re.compile(r"<redacted:([a-z0-9_-]+)>")
#: The rule of an event that lost part of a value split over two: the mark is in the other one.
SPLIT_RULE = "split-secret"

log = logging.getLogger(__name__)


class Hit(NamedTuple):
    """Event `index` of the batch had `count` values hidden."""

    index: int
    rules: tuple[str, ...]
    count: int


def find_hits(before: Sequence[dict], after: Sequence[dict]) -> list[Hit]:
    """The events the scrub changed."""
    hits = []
    for index, (typed, saved) in enumerate(zip(before, after, strict=True)):
        if typed != saved:
            marks = _count_marks(saved) - _count_marks(typed)
            hits.append(Hit(index, tuple(sorted(marks)) or (SPLIT_RULE,), sum(marks.values())))
    return hits


def _count_marks(event: dict) -> Counter:
    return Counter(_MARKER.findall(json.dumps(event, ensure_ascii=False)))


def record_hidden_values(
    session_id: str, state: dict, path: Path, before: Sequence[dict], after: Sequence[dict],
    line_ends: Sequence[tuple[int, int]], sanitize: Callable[[Any], Any], find_root: Callable[[], str],
) -> None:
    """Add what this batch hid to the chat's record, and to that of `find_root()`, the chat whose agent is told.
    `line_ends`: per source line, how many of the batch's events came before its end, and the byte it ends at.
    Never raises: a chat is saved whether or not this is."""
    try:
        hits = find_hits(before, after)
        if hits:
            values = _make_values(session_id, state, path, hits, before, line_ends, sanitize)
            save_hidden_values(session_id, values)
            root = find_root()
            if root != session_id:
                save_hidden_values(root, values)
    except Exception:  # noqa: BLE001 -- see the docstring
        log.debug("hidden values not recorded", exc_info=True)


def _make_values(session_id, state, path, hits, before, line_ends, sanitize) -> list[HiddenValue]:
    places = {hit.index: _find_line(state["source_byte_end"], line_ends, hit.index) for hit in hits}
    turns = find_turns(state, path, [at for at, _ in places.values()], sanitize)
    stream, saved = state["stream_id"], load_hidden_record(session_id).values
    keys = {(value.digest, value.index): value.key for value in saved}
    prompts = QueuedPrompts(path, [
        value for value in saved if value.stream == stream and value.line_no < before[0]["line_no"]])
    values = []
    with open_transcript(path) as handle:
        for hit in hits:
            at, index = places[hit.index]
            handle.seek(at)
            raw = handle.readline()
            digest, line_no = get_line_digest(raw), before[hit.index]["line_no"]
            # A row sent again keeps the key it had, though the row it is a copy of may be gone from the file.
            known = keys.get((digest, index)) if has_own_field(raw) else None
            key = prompts.take_key(raw, hit.rules, hit.count, known or make_event_key(raw, digest, index, stream, line_no))
            values.append(HiddenValue(
                key=known or key, chat=session_id, stream=stream, line_no=line_no, turn=turns[at], rules=hit.rules,
                count=hit.count, path=str(state["path"]), at=at, digest=digest, index=index,
                has_pictures=_has_pictures(before[hit.index])))
    return values


def _find_line(start: int, line_ends: Sequence[tuple[int, int]], event: int) -> tuple[int, int]:
    """The byte the event's line starts at, and which of the line's events it is."""
    first = 0
    for events, end in line_ends:
        if event < events:
            return start, event - first
        start, first = end, events
    raise ValueError("an event past the batch's lines")


def _has_pictures(event: dict) -> bool:
    from ..journal.media.media import named_media  # noqa: PLC0415 -- the journal imports this folder

    return bool(named_media({"events": [event]}))
