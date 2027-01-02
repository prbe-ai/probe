"""Does the coding agent ask its person before it acts? Read from one hook's own payload, for every hook that needs it.

Claude Code and Codex say it (`permission_mode`, `approval_policy`); the others' payloads name no mode (None)."""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from typing import BinaryIO

BYPASS = "bypass"
DEFAULT = "default"
FULL_ACCESS = "danger-full-access"
#: How much of a log is read at once, from its end back.
CHUNK_BYTES = 1024 * 1024


def _get_sandbox(policy: object) -> "str | None":
    if isinstance(policy, dict):
        policy = policy.get("type") or policy.get("mode")
    return policy if isinstance(policy, str) else None


def get_mode(payload: dict, harness_id: str) -> "str | None":
    """BYPASS, DEFAULT, or None when the payload names no mode. A helper agent's payload says the helper's own."""
    mode = payload.get("permission_mode")
    policy = payload.get("approval_policy")
    if not (isinstance(mode, str) and mode) and not (isinstance(policy, str) and policy):
        return None
    if harness_id == "codex":  # harness-literal-ok: the one agent whose bypass can still be inside a sandbox
        # "never" alone is not bypass: inside a sandbox Codex still stops what it
        # would have asked about. Only a payload that NAMES full access is bypass.
        full = _get_sandbox(payload.get("sandbox_policy") or payload.get("sandbox")) == FULL_ACCESS
        wants = policy == "never" or mode == "bypassPermissions"
        return BYPASS if wants and full else DEFAULT
    return BYPASS if mode == "bypassPermissions" else DEFAULT


def add_turn_sandbox(payload: dict) -> dict:
    """`payload` with the `sandbox_policy` of its own turn. Codex's hooks name no sandbox (0.169): its log does, in the
    turn's `turn_context`, written before the turn's first hook. Unchanged when that cannot be read."""
    turn, path = payload.get("turn_id"), payload.get("transcript_path")
    if payload.get("sandbox_policy") or not isinstance(turn, str) or not turn or not isinstance(path, str):
        return payload
    try:
        with open(path, "rb", buffering=0) as log:
            context = read_last_context(log)
    except OSError:
        return payload
    if context is None or context.get("turn_id") != turn:
        return payload  # the last turn's settings are not this one's
    return {**payload, "sandbox_policy": context.get("sandbox_policy")}


def read_last_context(log: BinaryIO) -> "dict | None":
    """What the log's last `turn_context` entry says. Other entries may hold the word (a tool's own argument): passed by."""
    for line in read_lines_back_with(log, b'"turn_context"'):
        try:
            entry = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(entry, dict) and entry.get("type") == "turn_context" and isinstance(entry.get("payload"), dict):
            return entry["payload"]
    return None


def read_lines_back_with(log: BinaryIO, mark: bytes) -> Iterator[bytes]:
    """Each line of `log` that holds `mark`, the last first, read from its end only as far as asked. A turn of 200 MB
    is ordinary. `mark` in quotation marks is a key or a value of the line's own: inside a text they are escaped."""
    end = log.seek(0, os.SEEK_END)
    cut: "list[bytes]" = []  # the line the last read began inside of, its end first
    while end > 0:
        start = max(0, end - CHUNK_BYTES)
        lines = _read_at(log, start, end - start).split(b"\n")
        end = start
        cut.append(lines.pop())
        if not lines and start > 0:
            continue
        for line in (b"".join(reversed(cut)), *reversed(lines[1:] if start > 0 else lines)):
            if mark in line:
                yield line
        cut = lines[:1]


def _read_at(log: BinaryIO, start: int, size: int) -> bytes:
    log.seek(start)
    parts = []
    while size > 0 and (part := log.read(size)):
        parts.append(part)
        size -= len(part)
    return b"".join(parts)
