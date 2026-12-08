"""An ended chat parked with Probe off: what its restart may send, and how its server copy ends (alerts 12-07 T12).

Its off stretch stays open. A line goes only when the stretch's anchor line ties it to before Probe went off
(`get_held_from`) AND it is stamped before the stretch's padded start; nothing past the scanned end goes while the
stretch stays open (`get_restart_held`). A chat no anchor ties ends as it was sent (`make_finalize_body`).
"""

from __future__ import annotations

from ... import off_times

#: The journal key of a restart whose gap must reopen at the scanned end before any upload:
#: `{"stream_id": the restarted stream, "at": the scanned end}` (the caller clears it, `clear_gap_reopen`).
GAP_REOPEN_STATE = "gap_reopen"
#: The restart state's key for what an ended-off restart holds: `{"from": scanned end, "off_at": the open
#: stretch's start}`. Held while that stretch is open in the session's `.offtimes`.
HELD_STATE = "held"


def get_held_from(anchor_ends: list | None) -> int | None:
    """Where the open (last) stretch's anchor line ends in the file, when it is there exactly once; None else."""
    end = anchor_ends[-1] if isinstance(anchor_ends, list) and anchor_ends else None
    return end if type(end) is int else None


def get_closed_vouch(state: dict, vouch: dict) -> dict:
    """`vouch` with its held (open) stretch closed when the session's `.offtimes` closed it since (Probe on
    again): the lines after it are judged by that end. Open, as saved, while it is open or cannot be read."""
    on_at = _load_held_end(state)
    stretches = vouch.get("stretches")
    if on_at is None or not (isinstance(stretches, list) and stretches and stretches[-1][1] is None):
        return vouch
    return {**vouch, "stretches": [*stretches[:-1], [stretches[-1][0], on_at]]}


def get_restart_held(state: dict) -> int | None:
    """Where a held restart's lines stop being sent (the scanned end) while its stretch is open; None else."""
    held = _get_held(state)
    if held is None or _load_held_end(state) is not None:
        return None
    return held["from"]


def is_covered(ranges: list, size: int) -> bool:
    """Do `ranges` (`[from, to)`, overlapping or not) together cover `[0, size)`?"""
    reached = 0
    for start, end in sorted((r[0], size if r[1] is None else r[1]) for r in ranges):
        if start > reached:
            return False
        reached = max(reached, end)
    return reached >= size


def make_finalize_body(state: dict, protocol: int, version: int | None) -> dict:
    """A batch that finalizes the server's copy at what it holds, sending no line (its file changed since)."""
    end, lines, events = state["source_byte_end"], state["source_line_end"], state["event_end"]
    body = {"protocol_version": protocol, "session_id": state["session_id"], "stream_id": state["stream_id"],
            "batch_seq": state["last_seq"] + 1, "source_byte_start": end, "source_byte_end": end,
            "source_line_start": lines, "source_line_end": lines, "event_start": events, "event_end": events,
            "prefix_sha256": state["prefix_sha256"], "finalize": True}
    if version is not None:
        body["fragment_version"] = version
    return body


def _get_held(state: dict) -> dict | None:
    from .restart import RESTART_STATE

    restart = state.get(RESTART_STATE)
    held = restart.get(HELD_STATE) if isinstance(restart, dict) else None
    if isinstance(held, dict) and type(held.get("from")) is int and type(held.get("off_at")) in (int, float):
        return held
    return None


def _load_held_end(state: dict) -> float | None:
    """When the held stretch closed in the session's `.offtimes` (found by its start), or None."""
    held = _get_held(state)
    if held is None:
        return None
    try:
        record = off_times.load_off_times(state["session_id"])
    except (OSError, ValueError, KeyError):
        return None
    for start, end in (record or {}).get("stretches") or ():
        if start == held["off_at"] and end is not None:
            return float(end)
    return None
