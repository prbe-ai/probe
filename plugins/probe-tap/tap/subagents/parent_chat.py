"""The captured chats whose sub-agents may be sent, and when Probe was on for each."""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from tap import config as cfg
from tap.transcripts import capture_gate, capture_off_times, off_times
from tap.transcripts.journal import DESTINATION_NAME, ReconciliationRequired
from tap.transcripts.journal.ensure import CARRIED_GAPS_STATE

log = logging.getLogger("probe-research-tap.subagents")

#: The capture source whose sub-agents write chats of their own (`<chat>/subagents/**/agent-*.jsonl`).
SUBAGENT_SOURCE = "claude_code"  # harness-literal-ok: only its sub-agents write these files
#: The journal's two session tables (`Journal.sessions`: a protocol-3 row wins).
_TABLES = ("sessions", "fragment_sessions")
#: `{(chat, the byte ranges another team has of it): stretches}`: read once, a range's bytes never change.
_other_team: dict[tuple, list] = {}
_OTHER_TEAM_MAX = 256


@dataclass(frozen=True)
class ParentChat:
    """A chat a recorder of this computer captured, from its row in the journal."""

    session_id: str
    path: Path
    cwd: str | None
    is_deleted: bool
    #: The journal it is captured in: one server, team and agent.
    journal_folder: Path
    #: Byte ranges of it that went to another team (an account switch), as its own journal says.
    carried_gaps: tuple = ()
    #: Byte ranges of it that went to this team.
    sent_ranges: tuple = ()

    @property
    def subagents_folder(self) -> Path:
        return self.path.with_suffix("") / "subagents"

    def is_sending(self) -> bool:
        """May anything of its sub-agents go now: Probe is on for it, and capture for its folder?"""
        return (not self.is_deleted and not capture_gate.verdict(self.session_id).blocked
                and not (self.cwd and cfg.cwd_disabled(Path(self.cwd))))


def load_parent_chats(journal_folder: Path) -> Iterator[ParentChat]:
    """The chats captured live in the journal in `journal_folder` (an import's rows never are). Read-only."""
    states: dict[str, dict] = {}
    with _open(journal_folder / "state.sqlite3") as connection:
        for table in _TABLES:
            for session_id, state in connection.execute(f"SELECT session_id,state FROM {table}"):
                states[session_id] = json.loads(state)
    for session_id, state in states.items():
        path = Path(state.get("path") or "")
        # A deleted chat's row says so and nothing else is left of its capture (`Journal.mark_deleted`).
        if (state.get("live_enabled") or state.get("deleted")) and path.stem == session_id:
            yield ParentChat(session_id, path, state.get("cwd"), bool(state.get("deleted")),
                             journal_folder, _get_carried(state), tuple(_get_sent_ranges(state)))


def _open(database: Path):
    return contextlib.closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True, timeout=5))


def _get_carried(state: dict) -> tuple:
    return tuple((gap[0], gap[1]) for gap in state.get(CARRIED_GAPS_STATE) or ())


def begin_timing() -> None:
    """Keep off times from now on, before a sub-agent runs: lines from before that are never sent."""
    with contextlib.suppress(OSError, ValueError):
        off_times.save_off_times_start()
        capture_off_times.load_capture_off_times(SUBAGENT_SOURCE)


def load_vouch(parent: ParentChat) -> dict | None:
    """When `parent` was captured for this team (`off_times.get_vouch`), or None: not now, or not known. A line of
    a sub-agent stamped while Probe or capture was off, while another team had the chat, or before this computer
    timed that, is never sent."""
    gate = capture_gate.verdict(parent.session_id)
    if gate.blocked:
        return None
    try:
        record = off_times.load_off_times(parent.session_id)
        untimed = _find_untimed_marks(record, gate.gaps)
        if untimed or _is_left_open(record):
            record = _save_vouch_start(parent.session_id, untimed)
            if record is None:
                return None
        others = _load_other_team_stretches(parent)
        capture_since, capture_off = capture_off_times.load_capture_off_times(SUBAGENT_SOURCE)
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, ReconciliationRequired):
        return None
    if others is None:
        return None
    others = [*others, *capture_off]
    if record is None:
        return off_times.get_vouch(max(capture_since, off_times.save_off_times_start()), others)
    stretches = [list(stretch) for stretch in record["stretches"]]
    if stretches and 0 in record["marks"] and not record.get(off_times.FOLDED_KEY):
        stretches[0][0] = 0.0  # off from its first line: the switch was only seen later
    return off_times.get_vouch(max(capture_since, float(record["since"])), [*stretches, *others])


def _find_untimed_marks(record: dict | None, gaps: list) -> list[int]:
    """Where the gaps start that a writer opened without keeping their time."""
    marks = set(record["marks"]) if record is not None else set()
    return [gap[0] for gap in gaps if gap[0] not in marks]


def _is_left_open(record: dict | None) -> bool:
    """Did a writer that kept no time close its last off stretch (Probe is on again)?"""
    return record is not None and bool(record["stretches"]) and record["stretches"][-1][1] is None


def _save_vouch_start(session_id: str, untimed: list[int]) -> dict | None:
    """As when a rewritten chat is sent again: a stretch left open ends now, and Probe vouches for a chat with an
    untimed gap from now on. None when it could not be kept (tried again next time)."""
    now, record = time.time(), None
    with capture_gate.locked(session_id):
        for mark in untimed:
            record = off_times.save_off_time(session_id, off_at=now, mark=mark, on_at=now, since=now)
        if not untimed:
            record = off_times.save_off_time(session_id, on_at=now)
    return record


def _load_other_team_stretches(parent: ParentChat) -> list | None:
    """When the chat's lines went to another team and not to this one, as off stretches: its sub-agents' lines of
    then stay out of this one too. The last has no end until the chat writes for this team again. None: not known."""
    ranges = _get_uncovered({*parent.carried_gaps, *_load_other_team_ranges(parent)}, parent.sent_ranges)
    key = (parent.session_id, ranges)
    if key not in _other_team:
        found = [_load_stretch(parent.path, start, end) for start, end in ranges]
        if None in found:
            return None
        if any(stretch[1] is None for stretch in found):
            return found  # asked again next time
        if len(_other_team) >= _OTHER_TEAM_MAX:
            _other_team.clear()
        _other_team[key] = found
    return _other_team[key]


def _get_uncovered(ranges: set[tuple[int, int]], covered: tuple) -> tuple:
    """`ranges` in order, less what `covered` (in order) holds."""
    left = []
    for start, end in sorted(ranges):
        for own_start, own_end in covered:
            if own_end <= start or own_start >= end:
                continue
            if own_start > start:
                left.append((start, own_start))
            start = own_end
        if start < end:
            left.append((start, end))
    return tuple(left)


def _load_other_team_ranges(parent: ParentChat) -> list[tuple[int, int]]:
    """What each other team's journal on this computer (same server and agent) sent of the chat: its own journal
    learns of it only when the chat is recorded here again (`Journal._update_carried_gaps`)."""
    own = _load_destination(parent.journal_folder)
    ranges = []
    for folder in parent.journal_folder.parent.iterdir():
        other = _load_destination(folder) if folder != parent.journal_folder else None
        if other is None or own is None or other[:2] != own[:2] or other[2] == own[2]:
            continue
        if not (folder / "state.sqlite3").is_file():
            continue
        with _open(folder / "state.sqlite3") as connection:
            tables = {name for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in reversed(_TABLES):
                row = connection.execute(f"SELECT state FROM {table} WHERE session_id=?",
                                         (parent.session_id,)).fetchone() if table in tables else None
                if row is not None:
                    ranges += _get_sent_ranges(json.loads(row[0]))
                    break
    return ranges


def _get_sent_ranges(state: dict) -> list[tuple[int, int]]:
    """What one journal sent of its chat: all up to its cursor, less what it left to other teams."""
    ranges, start = [], 0
    for gap in [*sorted(_get_carried(state)), (state.get("source_byte_end", 0),) * 2]:
        if gap[0] > start:
            ranges.append((start, gap[0]))
        start = max(start, gap[1])
    return ranges


def _load_destination(folder: Path) -> tuple[str, str, str] | None:
    """`(server, agent, team)` of a journal folder; None when it is none."""
    try:
        named = json.loads((folder / DESTINATION_NAME).read_text(encoding="utf-8"))
        return str(named["base_url"]).rstrip("/"), str(named["source"]), str(named["customer_id"])
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _load_stretch(path: Path, start: int, end: int) -> list | None:
    """`[from, to]`: the time of the first line at byte `start` (0.0 at the file's start) and of the first one
    at `end` or later (None: none yet)."""
    with path.open("rb") as handle:
        since = 0.0 if start == 0 else _read_next_time(handle, start)
        return None if since is None else [since, _read_next_time(handle, end)]


def _read_next_time(handle, offset: int) -> float | None:
    handle.seek(offset)
    for line in handle:
        moment = off_times.get_line_time(line)
        if moment is not None:
            return moment
    return None
