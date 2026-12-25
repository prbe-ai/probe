"""Which sub-agent files have something to send, without looking at finished ones again."""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass, field
from pathlib import Path

from tap.subagents.parent_chat import ParentChat
from tap.transcripts import capture_gate
from tap.transcripts.session_identity import get_subagent_session_id

#: `agent-<id>.jsonl`: a sub-agent's transcript, at any depth below its chat's `subagents` folder
#: (a workflow's are in `subagents/workflows/<run>/`).
_SUBAGENT_FILE = re.compile(r"agent-(?P<agent_id>[A-Za-z0-9._-]+)\.jsonl")
#: How deep below `subagents` files are looked for.
_MAX_DEPTH = 6


@dataclass(frozen=True)
class SubagentFile:
    path: Path
    #: The id its chat has on every machine, in an import too (`get_subagent_session_id`).
    session_id: str
    parent: ParentChat
    size: int
    mtime: float
    #: The file itself: a link, or another file put in its place, is never read (`pinned`).
    identity: tuple[int, int]

    @property
    def signature(self) -> tuple:
        return (self.identity, self.size, self.mtime)


@dataclass
class SubagentFinder:
    """Remembers each chat whose sub-agents are all sent, by how its own file and its sub-agents' folders
    looked: a sub-agent that starts, or goes on, changes one of them (its chat writes a line first)."""

    _settled: dict[str, tuple] = field(default_factory=dict)

    def find_files(self, parent: ParentChat) -> tuple[list[SubagentFile], tuple]:
        """The chat's sub-agent files and how it looks now (for `set_settled`); none when it is settled."""
        look = self._settled.get(parent.session_id)
        if look is not None:
            if look == _get_look(parent, [folder for folder, _mtime in look[1]]):
                return [], look
            del self._settled[parent.session_id]
        seen = capture_gate.get_file_signature(parent.path)
        folders: list[tuple[str, int | None]] = []
        files: dict[str, SubagentFile] = {}
        _walk(parent, str(parent.subagents_folder), folders, files, depth=0)
        return list(files.values()), (seen, tuple(folders))

    def set_settled(self, parent: ParentChat, look: tuple) -> None:
        self._settled[parent.session_id] = look


def _get_look(parent: ParentChat, folders: list[str]) -> tuple:
    return capture_gate.get_file_signature(parent.path), tuple((folder, _get_mtime(folder)) for folder in folders)


def _get_mtime(folder: str) -> int | None:
    try:
        return os.stat(folder).st_mtime_ns
    except OSError:
        return None


def _walk(parent: ParentChat, folder: str, folders: list, files: dict[str, SubagentFile], *, depth: int) -> None:
    folders.append((folder, _get_mtime(folder)))  # before it is listed: a file added since is seen next time
    try:
        with os.scandir(folder) as found:
            entries = sorted(found, key=lambda entry: entry.name)
    except OSError:
        return
    for entry in entries:
        try:
            if entry.is_dir(follow_symlinks=False):
                if depth < _MAX_DEPTH:
                    _walk(parent, entry.path, folders, files, depth=depth + 1)
                continue
            named = _SUBAGENT_FILE.fullmatch(entry.name)
            if named is None:
                continue
            looked = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        session_id = get_subagent_session_id(parent.session_id, named["agent_id"])
        if session_id is not None and stat.S_ISREG(looked.st_mode):
            files.setdefault(session_id, SubagentFile(
                Path(entry.path), session_id, parent, looked.st_size, looked.st_mtime, (looked.st_dev, looked.st_ino)))
