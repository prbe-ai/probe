"""When an agent's chats did not stream from this machine (`capture.turn_off`), per agent: the capture plugin leaves
out what a chat's sub-agents wrote then. The chats' own lines are sealed by byte (`cli/capture/seal.py`), which
says nothing about another file."""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
from pathlib import Path

from . import capture_gate

#: Beside the sessions folder: `{"v", "since": when this machine began timing them, "sources": {agent: stretches}}`.
CAPTURE_OFF_TIMES_NAME = "capture-off-times.json"
CAPTURE_OFF_TIMES_VERSION = 1
#: Past this many the oldest two become one (what was written between them is held back, never sent).
MAX_CAPTURE_STRETCHES = 256
#: The lock of its writers, beside the chats' own (`capture_gate.locked`).
_LOCK_NAME = "capture-off-times"


def load_capture_off_times(source: str) -> tuple[float, list[list[float]]]:
    """`(since, stretches)` for one agent; timing begins now on the first call. ValueError or OSError when the
    file is there and does not read, or cannot be made."""
    path = _get_file()
    try:
        record = _read(path)
    except FileNotFoundError:
        with capture_gate.locked(_LOCK_NAME):
            try:
                record = _read(path)  # another process made it meanwhile
            except FileNotFoundError:
                record = {"v": CAPTURE_OFF_TIMES_VERSION, "since": time.time(), "sources": {}}
                _write(path, record)
    return record["since"], record["sources"].get(source, [])


def save_capture_off_time(source: str, off_at: float | None, on_at: float) -> bool:
    """Add one stretch (`off_at` None: not known, all of the time before). The same off saved again grows to the
    later `on_at`. Written or not."""
    try:
        with capture_gate.locked(_LOCK_NAME):
            _add_stretch(_get_file(), source, 0.0 if off_at is None else float(off_at), float(on_at))
    except OSError:
        return False
    return True


def _add_stretch(path: Path, source: str, start: float, on_at: float) -> None:
    try:
        record = _read(path)
    except (FileNotFoundError, ValueError):  # what it held is lost: timing starts again
        record = {"v": CAPTURE_OFF_TIMES_VERSION, "since": time.time(), "sources": {}}
    stretches = record["sources"].setdefault(source, [])
    if stretches and stretches[-1][0] == start:
        stretches[-1][1] = max(stretches[-1][1], on_at)
    else:
        stretches.append([start, max(start, on_at)])
    if len(stretches) > MAX_CAPTURE_STRETCHES:
        stretches[:2] = [[stretches[0][0], max(stretches[0][1], stretches[1][1])]]
    _write(path, record)


def _get_file() -> Path:
    return capture_gate.sessions_dir().parent / CAPTURE_OFF_TIMES_NAME


def _read(path: Path) -> dict:
    record = json.loads(path.read_text(encoding="utf-8"))
    if not (isinstance(record, dict) and record.get("v") == CAPTURE_OFF_TIMES_VERSION
            and _is_time(record.get("since")) and isinstance(record.get("sources"), dict)
            and all(isinstance(stretches, list) and all(_is_stretch(s) for s in stretches)
                    for stretches in record["sources"].values())):
        raise ValueError("not a capture off-times record this reader knows")
    return record


def _is_time(value: object) -> bool:
    return type(value) in (int, float) and value >= 0


def _is_stretch(value: object) -> bool:
    return isinstance(value, list) and len(value) == 2 and all(_is_time(moment) for moment in value)


def _write(path: Path, record: dict) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
