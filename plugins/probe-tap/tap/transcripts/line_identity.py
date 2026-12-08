"""A transcript line's identity that survives Codex rewriting its rollout (alerts 12-07 T11/T12).

A migration (`codex migrate-rollouts`) renames a new copy over the same path: every line gains a top-level
`ordinal`, `session_meta` gains `history_mode` (and renumbers `subagent_history_start_ordinal`), and a
`None` field may now be written as `null` (`"content":null` on reasoning). Measured on codex-cli 0.169.0:
only those differ. The canonical form drops them, so the same line reads the same before and after.

Stdlib only (vendored into the tap as `tap/transcripts/line_identity.py`).
"""

from __future__ import annotations

import hashlib
import json
import re

#: Top-level keys a rewrite adds or renumbers on every line.
_LINE_KEYS = frozenset({"ordinal"})
#: `session_meta` payload keys a migration adds or renumbers.
_META_KEYS = frozenset({"history_mode", "subagent_history_start_ordinal"})
#: What a migration inserted into a line's bytes, right after its leading timestamp, and into line 1.
_ORDINAL_BYTES = re.compile(rb'^(\{"timestamp":"[^"\\]*",)"ordinal":\d+,')
_SESSION_META_BYTES = b'"type":"session_meta"'
_HISTORY_MODE_BYTES = (b'"history_mode":"paginated",', b',"history_mode":"paginated"')


def get_canonical_line(parsed: dict) -> bytes:
    """`parsed` (one parsed line) as sorted-key JSON without what a rewrite changes (see the header)."""
    line = {key: value for key, value in parsed.items() if key not in _LINE_KEYS}
    payload = line.get("payload")
    if line.get("type") == "session_meta" and isinstance(payload, dict):
        line["payload"] = {key: value for key, value in payload.items() if key not in _META_KEYS}
    return json.dumps(_drop_nulls(line), sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=True).encode("utf-8", "surrogatepass")


def get_line_key(parsed: dict) -> str:
    """The line's identity: its own `timestamp` and `type` with the canonical form's sha256, as one hex digest."""
    stamp = parsed.get("timestamp") if isinstance(parsed.get("timestamp"), str) else ""
    kind = parsed.get("type") if isinstance(parsed.get("type"), str) else ""
    digest = hashlib.sha256()
    for part in (stamp.encode("utf-8", "surrogatepass"), kind.encode("utf-8", "surrogatepass"),
                 get_canonical_line(parsed)):
        digest.update(len(part).to_bytes(8, "big"))
        digest.update(part)
    return digest.hexdigest()


def get_canonical_digest(raw: bytes) -> str | None:
    """sha256 of a raw line's canonical form, or None when it is not one JSON object."""
    if not raw.lstrip().startswith(b"{"):
        return None
    try:
        parsed = json.loads(raw)
    except (ValueError, RecursionError):
        return None
    if not isinstance(parsed, dict):
        return None
    try:
        return hashlib.sha256(get_canonical_line(parsed)).hexdigest()
    except (TypeError, ValueError, RecursionError):
        return None


def get_unmigrated_bytes(raw: bytes) -> bytes:
    """A migrated line's bytes as the legacy file held them, where a migration only inserted them (most lines)."""
    line = _ORDINAL_BYTES.sub(rb"\1", raw, count=1)
    if _SESSION_META_BYTES in line[:200]:  # only `session_meta` gains it, in its payload
        for inserted in _HISTORY_MODE_BYTES:
            line = line.replace(inserted, b"", 1)
    return line


def _drop_nulls(value: object) -> object:
    if isinstance(value, dict):
        return {key: _drop_nulls(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_drop_nulls(item) for item in value]
    return value
