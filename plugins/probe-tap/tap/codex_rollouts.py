"""Find every rollout file of one Codex thread, and the one Codex writes now.

`probe.shared.harness.harnesses.codex.rollouts` (the service reaches it as Codex's `session_files` facet), kept
byte-identical in the tap as `tap/codex_rollouts.py` (the tap imports no `probe`): `agent/tests/test_codex_rollouts.py`
fails when the copies drift. Standard library only.
"""

from __future__ import annotations

import contextlib
import os
import re
import sqlite3
from pathlib import Path
from urllib.parse import quote

#: Codex's thread index, beside its `sessions` folder (codex-rs `state/src/sqlite.rs` STATE_DB_FILENAME).
STATE_DB = "state_5.sqlite"
#: A thread id is a UUID: anything else would be a glob pattern.
_THREAD_ID = re.compile(r"[A-Za-z0-9-]{1,128}")
#: How long a read of the index may wait on Codex's own write lock (seconds).
_INDEX_TIMEOUT_S = 0.5
#: A `thread/revert`'s rollout id after the thread's (`…-<sid>_<id>.jsonl`): a UUID, never another name (a backup).
_REVERT_ID = r"_[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\.jsonl"


def find_codex_rollouts(folder: Path, sid: str) -> list[Path]:
    """Every rollout of thread `sid` under `folder` (Codex's `sessions`), the one Codex writes now first
    (`find_live_codex_rollout`), the rest in name order. Two names: `rollout-<ts>-<sid>.jsonl`, and
    `rollout-<ts>-<sid>_<rollout id>.jsonl`, the new file a `thread/revert` starts (the old one stays)."""
    found = _list_rollouts(folder, sid)
    live = _pick_live(folder, sid, found)
    return [live, *(path for path in found if path != live)] if live is not None else found


def find_live_codex_rollout(folder: Path, sid: str) -> Path | None:
    """The rollout Codex writes now: the one its thread index names (read-only), else the newest revert's
    (its rollout id is a time-ordered UUIDv7). None when neither tells (no file, or only copies of one name)."""
    return _pick_live(folder, sid, _list_rollouts(folder, sid))


def find_sessions_root(rollout: Path) -> Path | None:
    """The `sessions` folder a dated rollout (`<sessions>/YYYY/MM/DD/<name>`) is in; None for any other path."""
    day = rollout.parent
    if len(day.parts) < 4 or not all(part.isdigit() for part in (day.name, day.parent.name, day.parent.parent.name)):
        return None
    return day.parent.parent.parent


def _list_rollouts(folder: Path, sid: str) -> list[Path]:
    if not _THREAD_ID.fullmatch(sid or ""):
        return []
    if not folder.is_dir():
        return []
    # One walk for both names. A folder the walk cannot read raises (OSError), never skipped (as `rglob` does):
    # "none found" would close a gap at 0.
    revert = re.compile(rf".*-{re.escape(sid)}{_REVERT_ID}")
    found = []
    for root, _folders, names in os.walk(folder, onerror=_raise):
        found += [Path(root, name) for name in names if name.endswith(f"-{sid}.jsonl") or revert.fullmatch(name)]
    return sorted(found)


def _raise(error: OSError) -> None:
    raise error


def _pick_live(folder: Path, sid: str, found: list[Path]) -> Path | None:
    if not found:
        return None
    indexed = _load_indexed_path(folder, sid)
    if indexed is not None:
        for path in found:
            with contextlib.suppress(OSError):
                if path == indexed or os.path.samefile(path, indexed):
                    return path
    reverts = [path for path in found if f"-{sid}_" in path.name]
    return max(reverts, key=lambda path: path.name.rsplit("_", 1)[1]) if reverts else None


def _load_indexed_path(folder: Path, sid: str) -> Path | None:
    """`threads.rollout_path` for `sid` in Codex's index, opened read-only; None when it cannot be read
    (no file, a locked or older index, no such table or column, no row)."""
    index = folder.parent / STATE_DB
    if not index.is_file():
        return None
    try:
        connection = sqlite3.connect(f"file:{quote(str(index))}?mode=ro", uri=True, timeout=_INDEX_TIMEOUT_S)
    except (sqlite3.Error, OSError):
        return None
    try:
        row = connection.execute("SELECT rollout_path FROM threads WHERE id = ?", (sid,)).fetchone()
    except sqlite3.Error:
        return None
    finally:
        connection.close()
    value = row[0] if row else None
    return Path(value) if isinstance(value, str) and value else None
