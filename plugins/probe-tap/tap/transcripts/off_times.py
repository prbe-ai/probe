"""When a session was off, as times: its `<sid>.offtimes` record and the byte ranges they cover in a file.

A gap file holds off stretches as byte ranges of the transcript, which point at the wrong lines once
earlier bytes change. A rewritten chat sent again from byte 0 (`Journal.restart_stream`) maps these
times onto its new file instead, by each line's own `timestamp` (12-02 plan T5, Codex OV1).

The record: `{"v": 1, "sid", "since", "stretches": [[off_at, on_at|null], ...], "marks": [...],
"transcript": path|null}`, epoch seconds, 0600, replaced whole under the session's gap-file lock
(`capture_gate.locked`).
`since`: Probe vouches for this chat's off times from then on (this machine's `off-times-since` when
it began, later when a gap no writer here timed turned up). `marks`: where the gaps this record
timed start (transcript bytes), so a gap it did not time is told apart. Never pruned with settled
gaps: `session_marker.prune` keeps one holding a stretch or a later `since` whatever its age, so a
restart never forgets an off stretch.

Stdlib only; imports between the tap-core modules stay relative.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .pinned import open_transcript

OFF_TIMES_SUFFIX = ".offtimes"
OFF_TIMES_VERSION = 1
#: Beside the sessions folder: when this machine's Probe began timing off stretches (epoch seconds).
OFF_TIMES_START_NAME = "off-times-since"
#: A line starting with this names its time first (Codex): read without parsing the rest.
_TIMESTAMP_FIRST = b'{"timestamp":'
#: Top-level keys naming a line's time, in the order they are asked.
_TIME_KEYS = ("timestamp", "time", "created_at")
_FRACTION = re.compile(r"\.(\d+)")
#: Epoch values past this are milliseconds.
_MILLISECONDS_FROM = 10**11


def get_off_times_file(sid: str, sessions: Path | None = None) -> Path:
    from .capture_gate import sessions_dir

    return (sessions_dir() if sessions is None else sessions) / f"{sid}{OFF_TIMES_SUFFIX}"


def load_off_times(sid: str, sessions: Path | None = None) -> dict | None:
    """The session's record, or None without one. ValueError or OSError when it is there and does not read."""
    try:
        data = json.loads(get_off_times_file(sid, sessions).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not (
        isinstance(data, dict) and data.get("v") == OFF_TIMES_VERSION and _is_time(data.get("since"))
        and isinstance(data.get("stretches"), list) and isinstance(data.get("marks"), list)
        and all(_is_stretch(s) for s in data["stretches"])
    ):
        raise ValueError("not an off-times record this reader knows")
    return data


def save_off_times_start(sessions: Path | None = None) -> float:
    """When this machine began timing off stretches: read, or written now on the first call. Never raises
    (a start that cannot be kept is now: Probe vouches for nothing before it)."""
    from .capture_gate import sessions_dir

    path = (sessions_dir() if sessions is None else sessions).parent / OFF_TIMES_START_NAME
    now = time.time()
    with contextlib.suppress(OSError, ValueError):
        return float(path.read_text(encoding="utf-8").strip())
    with contextlib.suppress(OSError):
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(repr(now))
    with contextlib.suppress(OSError, ValueError):
        return float(path.read_text(encoding="utf-8").strip())  # another writer's, when it won the race
    return now


def save_off_time(
    sid: str, *, off_at: float | None = None, mark: int | None = None, on_at: float | None = None,
    since: float | None = None, sessions: Path | None = None, transcript: object = None,
) -> bool:
    """Add to the session's record, under its gap-file lock: a stretch that opened at `off_at` (its gap
    starting at byte `mark`), the open one closing at `on_at` (none open: Probe vouches from `on_at`),
    or `since` moved later; `transcript` names its file (kept while that file is there). A record that
    does not read starts again from now. False when not written."""
    now = time.time()
    try:
        record = load_off_times(sid, sessions)
    except (OSError, ValueError):
        record = {"since": now}
    if record is None:
        record = {"since": save_off_times_start(sessions)}
    stretches = [list(s) for s in record.get("stretches") or []]
    marks = [m for m in record.get("marks") or [] if type(m) is int]
    vouched = float(record["since"])
    is_open = bool(stretches) and stretches[-1][1] is None
    if off_at is not None and not is_open:
        stretches.append([float(off_at), None])
    if off_at is not None and type(mark) is int and mark not in marks:
        marks.append(mark)
    if on_at is not None:
        if is_open or (off_at is not None and stretches):
            stretches[-1][1] = max(float(on_at), stretches[-1][0])
        else:
            vouched = max(vouched, float(on_at))  # its opening was not timed here
    if since is not None:
        vouched = max(vouched, float(since))
    named = str(transcript) if transcript is not None and str(transcript) else record.get("transcript")
    return _write(sid, {"v": OFF_TIMES_VERSION, "sid": sid, "since": vouched, "stretches": stretches,
                        "marks": marks, "transcript": named if isinstance(named, str) else None}, sessions)


def _write(sid: str, record: dict, sessions: Path | None) -> bool:
    path = get_off_times_file(sid, sessions)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        return True
    except OSError:
        return False
    finally:
        with contextlib.suppress(OSError):
            os.unlink(temporary)


def _is_time(value: object) -> bool:
    return type(value) in (int, float) and value >= 0


def _is_stretch(value: object) -> bool:
    return (isinstance(value, list) and len(value) == 2 and _is_time(value[0])
            and (value[1] is None or _is_time(value[1])))


# -- a file's lines against those times ------------------------------------------------

#: A stretch counts as off from this long before its `off_at`: a message stamped when it began may be
#: written after the switch moved, and clocks step.
OFF_PAD_SECONDS = 60.0
#: Lines longer than this are never held to read a time (the stage reader's own limit).
MAX_LINE_BYTES = 64 * 1024 * 1024
#: A line naming none of these keys names no time: not parsed.
_TIME_KEY_BYTES = (b'"timestamp"', b'"time"', b'"created_at"')


def get_line_time(line: bytes) -> float | None:
    """A transcript line's own time (finite epoch seconds), or None: its top-level `timestamp` (ISO-8601 or
    epoch: Codex, Claude Code), else Kimi Code's `time` or `created_at` (epoch milliseconds)."""
    if line.startswith(_TIMESTAMP_FIRST):
        return _to_epoch(_read_leading_value(line[len(_TIMESTAMP_FIRST):]))
    if not any(key in line for key in _TIME_KEY_BYTES):
        return None
    try:
        parsed = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(parsed, dict):
        return None
    for key in _TIME_KEYS:
        if key in parsed:
            moment = _to_epoch(parsed[key]) if key == "timestamp" or type(parsed[key]) in (int, float) else None
            if moment is not None:
                return moment
    return None


def _read_leading_value(rest: bytes) -> object:
    """The JSON value at the start of `rest` (a string or a number), or None."""
    rest = rest.lstrip()
    if rest.startswith(b'"'):
        end = rest.find(b'"', 1)
        return rest[1:end].decode("utf-8", "replace") if end > 0 else None
    match = re.match(rb"-?\d+(\.\d+)?", rest)
    return float(match.group(0)) if match else None


def _to_epoch(value: object) -> float | None:
    if type(value) in (int, float):
        seconds = float(value)
        seconds = seconds / 1000 if seconds >= _MILLISECONDS_FROM else seconds
        return seconds if math.isfinite(seconds) else None
    if not isinstance(value, str) or not value:
        return None
    text = value.strip().replace("Z", "+00:00").replace("z", "+00:00")
    # Python 3.10 reads 3 or 6 fraction digits only.
    text = _FRACTION.sub(lambda m: "." + (m.group(1) + "000000")[:6], text, count=1)
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        return None  # whose clock it is cannot be told
    return moment.astimezone(timezone.utc).timestamp()


def get_vouch(since: float | None, stretches: list) -> dict:
    """What a restarted stream judges each line by (`is_time_off`): `since` and the stretches, padded."""
    return {"since": since,
            "stretches": [[float(s[0]) - OFF_PAD_SECONDS, None if s[1] is None else float(s[1])] for s in stretches]}


def is_time_off(moment: float, vouch: dict) -> bool:
    """Was a line stamped `moment` maybe written while off: before `since`, or inside a (padded) stretch?"""
    since = vouch.get("since")
    if since is not None and moment < since:
        return True
    return any(s[0] <= moment and (s[1] is None or moment < s[1]) for s in vouch.get("stretches") or ())


def find_off_ranges(path: Path, stretches: list, since: float | None) -> list[list]:
    """The byte ranges `[from, to)` of `path`'s lines Probe cannot vouch were written while on. A timed line
    is off when its time, or the latest time any line before it named (clocks step, lines are copied in),
    is before `since` or inside a stretch (`is_time_off`). An untimed line is off when no line before it
    named a time, or a stretch reaches past the latest one (it may have been written in it)."""
    vouch = get_vouch(since, stretches)
    is_bounded = since is not None or bool(stretches)
    ranges: list[list] = []
    latest: float | None = None
    with open_transcript(path) as handle:  # a pinned one: never a link or FIFO (`pinned`)
        for offset, line, length in _read_lines(handle):
            moment = get_line_time(line)
            if moment is not None:
                latest = moment if latest is None else max(latest, moment)
                is_off = is_time_off(moment, vouch) or is_time_off(latest, vouch)
            elif latest is None:
                is_off = is_bounded
            else:
                is_off = is_time_off(latest, vouch) or any(
                    s[1] is None or s[1] > latest for s in vouch["stretches"])
            if is_off:
                end = offset + length
                if ranges and ranges[-1][1] == offset:
                    ranges[-1][1] = end
                else:
                    ranges.append([offset, end])
    return ranges


def is_begun_before(path: Path, since: float, size: int) -> bool:
    """Does a line in `path`'s first `size` bytes name a time before `since` (the chat began before Probe
    timed it here)? A line naming no time never decides: it is off only after such a line."""
    with open_transcript(path) as handle:
        for offset, line, _length in _read_lines(handle):
            if offset >= size:
                return False
            moment = get_line_time(line)
            if moment is not None and moment < since:
                return True
    return False


def _read_lines(handle):
    """`(offset, line, length)` of each line, its newline included; the last may lack one. A line longer
    than MAX_LINE_BYTES yields only its head (read past, never held)."""
    offset = 0
    while True:
        line = handle.readline(MAX_LINE_BYTES)
        if not line:
            return
        length = len(line)
        if length == MAX_LINE_BYTES and not line.endswith(b"\n"):
            while True:
                rest = handle.readline(MAX_LINE_BYTES)
                length += len(rest)
                if not rest or rest.endswith(b"\n"):
                    break
        yield offset, line, length
        offset += length
