"""When a session was off, as times: its `<sid>.offtimes` record and the byte ranges they cover in a file.

A gap file holds off stretches as byte ranges of the transcript, which point at the wrong lines once
earlier bytes change. A rewritten chat sent again from byte 0 (`Journal.restart_stream`) maps these
times onto its new file instead, by each line's own `timestamp` (12-02 plan T5, Codex OV1).

The record: `{"v": 1, "sid", "since", "stretches": [[off_at, on_at|null], ...], "marks": [...],
"anchors": [anchor|null, ...], "transcript": path|null}`, epoch seconds, 0600, replaced whole under the
session's gap-file lock (`capture_gate.locked`).
`since`: Probe vouches for this chat's off times from then on (this machine's `off-times-since` when
it began, later when a gap no writer here timed turned up). `marks`: where the gaps this record
timed start (transcript bytes), so a gap it did not time is told apart. `anchors`, one per stretch: the
line that ended where its gap began (`load_anchor`), so a restart finds that place by position, not
time; a key older readers never look at, and older writers drop (the time rule then). Never pruned with settled
gaps: `session_marker.prune` keeps one holding a stretch or a later `since` whatever its age, so a
restart never forgets an off stretch.

Stdlib only; imports between the tap-core modules stay relative.
"""

from __future__ import annotations

import contextlib
import hashlib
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
#: The record's key for each stretch's anchor line (`load_anchor`).
ANCHORS_KEY = "anchors"
#: A line longer than this is never an anchor: hashing it would stall the look that opens a gap.
MAX_ANCHOR_BYTES = 4 * 1024 * 1024
_ANCHOR_CHUNK = 64 * 1024
_SHA256_HEX = re.compile(r"[0-9a-f]{64}")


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
    sid: str, *, off_at: float | None = None, mark: int | None = None, anchor: dict | None = None,
    on_at: float | None = None, since: float | None = None, sessions: Path | None = None,
    transcript: object = None,
) -> bool:
    """Add to the session's record, under its gap-file lock: a stretch that opened at `off_at` (its gap
    starting at byte `mark`, after the line `anchor` names), the open one closing at `on_at` (none open:
    Probe vouches from `on_at`), or `since` moved later; `transcript` names its file (kept while that
    file is there). A record that does not read starts again from now. False when not written."""
    now = time.time()
    try:
        record = load_off_times(sid, sessions)
    except (OSError, ValueError):
        record = {"since": now}
    if record is None:
        record = {"since": save_off_times_start(sessions)}
    stretches = [list(s) for s in record.get("stretches") or []]
    anchors = get_anchors(record)
    marks = [m for m in record.get("marks") or [] if type(m) is int]
    vouched = float(record["since"])
    is_open = bool(stretches) and stretches[-1][1] is None
    if off_at is not None and not is_open:
        stretches.append([float(off_at), None])
        anchors.append(anchor if _is_anchor(anchor) and type(mark) is int and mark > 0 else None)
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
                        "marks": marks, ANCHORS_KEY: anchors,
                        "transcript": named if isinstance(named, str) else None}, sessions)


def get_anchors(record: dict) -> list:
    """The record's anchor per stretch (None: none kept, the time rule). None for all when they do not
    line up with its stretches (an older writer dropped them, or they do not read)."""
    stretches = record.get("stretches") if isinstance(record.get("stretches"), list) else []
    anchors = record.get(ANCHORS_KEY)
    if not isinstance(anchors, list) or len(anchors) != len(stretches):
        return [None] * len(stretches)
    return [anchor if _is_anchor(anchor) else None for anchor in anchors]


def load_anchor(path: object, mark: object) -> dict | None:
    """The complete line of `path` ending at byte `mark` (where a gap begins), as `{"sha256", "length"}`.
    None at 0, mid-line, past MAX_ANCHOR_BYTES, naming no time, or unreadable. Never raises (a gap
    opens anyway)."""
    if not isinstance(path, (str, Path)) or type(mark) is not int or mark <= 0:
        return None
    try:
        with open_transcript(Path(path)) as handle:
            handle.seek(mark - 1)
            if handle.read(1) != b"\n":
                return None
            start = _find_line_start(handle, mark - 1)
            if start is None:
                return None
            handle.seek(start)
            line = handle.read(mark - start)
    except Exception:  # noqa: BLE001 -- an anchor not kept is the time rule, never a gap not opened
        return None
    if len(line) != mark - start or get_line_time(line) is None:
        return None  # a line naming no time (a blank, `{}`) is too easily another line
    return {"sha256": hashlib.sha256(line).hexdigest(), "length": len(line)}


def _find_line_start(handle, newline: int) -> int | None:
    """Where the line whose newline is at byte `newline` starts; None past MAX_ANCHOR_BYTES."""
    position = newline
    while position > 0:
        if newline - position > MAX_ANCHOR_BYTES:
            return None
        size = min(_ANCHOR_CHUNK, position)
        handle.seek(position - size)
        chunk = handle.read(size)
        found = chunk.rfind(b"\n")
        if found >= 0:
            start = position - size + found + 1
            return start if newline + 1 - start <= MAX_ANCHOR_BYTES else None
        position -= size
    return 0 if newline + 1 <= MAX_ANCHOR_BYTES else None


def _is_anchor(value: object) -> bool:
    return (isinstance(value, dict) and isinstance(value.get("sha256"), str)
            and _SHA256_HEX.fullmatch(value["sha256"]) is not None
            and type(value.get("length")) is int and 0 < value["length"] <= MAX_ANCHOR_BYTES)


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
#: written after the switch moved, and clocks step. Not for the lines up to a stretch's anchor line when
#: it is found once (`find_anchor_ends`): their position says they came before it began.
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
        if moment.tzinfo is None:
            return None  # whose clock it is cannot be told
        return moment.astimezone(timezone.utc).timestamp()
    except (ValueError, OverflowError):  # OverflowError: a time at the calendar's edge (year 1, 9999)
        return None


def get_vouch(since: float | None, stretches: list, anchor_ends: list | None = None) -> dict:
    """What a restarted stream judges each line by (`is_time_off`): `since`, the stretches padded, and
    where each one's anchor line ends in the file (`find_anchor_ends`) when any was found."""
    vouch = {"since": since,
             "stretches": [[float(s[0]) - OFF_PAD_SECONDS, None if s[1] is None else float(s[1])] for s in stretches]}
    if anchor_ends and any(type(end) is int for end in anchor_ends):
        vouch["anchor_ends"] = list(anchor_ends)
    return vouch


def is_time_off(moment: float, vouch: dict, offset: int | None = None) -> bool:
    """Was a line stamped `moment`, starting at byte `offset`, maybe written while off: before `since`, or
    inside a stretch? Without an anchor end (or an `offset`), a stretch holds its padded times. With
    one, a line after the anchor is held until `on_at`; a line up to it only by the stretch's own times,
    unpadded (its position says it came before the gap; a time inside the stretch says otherwise)."""
    since = vouch.get("since")
    if since is not None and moment < since:
        return True
    for stretch, end in _get_anchor_ends(vouch, offset):
        is_before_on = stretch[1] is None or moment < stretch[1]
        if end is None:
            starts = stretch[0]
        elif offset >= end:
            starts = -math.inf
        else:
            starts = stretch[0] + OFF_PAD_SECONDS  # its `off_at`
        if is_before_on and starts <= moment:
            return True
    return False


def _get_anchor_ends(vouch: dict, offset: int | None) -> list[tuple[list, int | None]]:
    """`(stretch, anchor end or None)` of each of the vouch's stretches; None too without an `offset`."""
    ends = vouch.get("anchor_ends") if offset is not None and isinstance(vouch.get("anchor_ends"), list) else []
    return [(stretch, ends[index] if index < len(ends) and type(ends[index]) is int else None)
            for index, stretch in enumerate(vouch.get("stretches") or ())]


def find_anchor_ends(path: Path, anchors: list, size: int | None = None) -> list:
    """Where each anchor line (`load_anchor`) ends in `path`'s first `size` bytes when it is there exactly
    once; None when it is not, or twice or more (which one is not known: the time rule)."""
    wanted: dict[int, list[int]] = {}
    for index, anchor in enumerate(anchors):
        if _is_anchor(anchor):
            wanted.setdefault(anchor["length"], []).append(index)
    ends: list = [None] * len(anchors)
    if not wanted:
        return ends
    counts = [0] * len(anchors)
    with open_transcript(path) as handle:  # a pinned one: never a link or FIFO (`pinned`)
        for offset, line, length in _read_lines(handle):
            if size is not None and offset + length > size:
                break
            indexes = wanted.get(length)
            if not indexes or len(line) != length:
                continue
            digest = hashlib.sha256(line).hexdigest()
            for index in indexes:
                if anchors[index]["sha256"] == digest:
                    counts[index] += 1
                    ends[index] = offset + length
    return [end if counts[index] == 1 else None for index, end in enumerate(ends)]


def find_off_ranges(
    path: Path, stretches: list, since: float | None, anchor_ends: list | None = None, size: int | None = None,
) -> list[list]:
    """The byte ranges `[from, to)` of `path`'s lines Probe cannot vouch were written while on. A timed line
    is off when its time, or the latest time any line before it named (clocks step, lines are copied in),
    is before `since` or inside a stretch (`is_time_off`). An untimed line is off when no line before it
    named a time, the timed line before it is off (copied in with it, wherever the latest time is), or a
    stretch reaches past the latest one (it may have been written in it), anchored or not. A stretch with
    an anchor end (`find_anchor_ends`) holds a timed line up to it only by its unpadded times, and every
    line after it until `on_at`. Only the lines in the first `size` bytes (those a restart hashed)."""
    vouch = get_vouch(since, stretches, anchor_ends)
    is_bounded = since is not None or bool(stretches)
    ranges: list[list] = []
    latest: float | None = None
    is_timed_off = False  # the last timed line's verdict
    with open_transcript(path) as handle:  # a pinned one: never a link or FIFO (`pinned`)
        for offset, line, length in _read_lines(handle):
            if size is not None and offset + length > size:
                break
            moment = get_line_time(line)
            if moment is not None:
                latest = moment if latest is None else max(latest, moment)
                is_off = is_timed_off = is_time_off(moment, vouch, offset) or is_time_off(latest, vouch, offset)
            elif latest is None:
                is_off = is_bounded
            else:
                # Anchored or not: no time says where it falls, so its position lifts nothing.
                is_off = is_timed_off or is_time_off(latest, vouch, offset) or any(
                    s[1] is None or s[1] > latest for s in vouch.get("stretches") or ())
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


def get_earliest_time(path: Path) -> float | None:
    """The earliest time a line of `path` names (lines copied in or a clock stepping back can come later), or
    None: none names one yet."""
    earliest = None
    with open_transcript(path) as handle:
        for _offset, line, _length in _read_lines(handle):
            moment = get_line_time(line)
            if moment is not None and (earliest is None or moment < earliest):
                earliest = moment
    return earliest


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
