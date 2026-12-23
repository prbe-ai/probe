#!/usr/bin/env python3
"""UserPromptSubmit: tell the chat's agent, once each, that its saved copy hid a value that looked like a key
(agent feedback D34, D46): the turn and the rule, never the value, and the command that keeps it.

Its own output, in every mode that uploads, a chat the researcher set by hand included. `off` saves nothing,
so it says nothing. Never in a helper agent's prompt.

STDLIB ONLY, PYTHON 3.9, FAIL-OPEN: any failure prints nothing and exits 0.
"""

from __future__ import annotations

import json
import sys

# Sibling imports, as `owed_hook.py`'s.
import _hook_harness
import _session_marker


def _is_off(session_id: str, cwd: object) -> bool:
    state = _session_marker.session_state(session_id)
    if state is None:
        state, _source = _session_marker.resolve_state_default(cwd if isinstance(cwd, str) and cwd else None)
    return state == _session_marker.STATE_OFF


def _is_switch_prompt(payload: dict) -> bool:
    """A `/probe` switch typed now: the prompt's hooks run side by side, so the state read here may be the old one.
    The next prompt tells it."""
    direction, _shape, _slug = _hook_harness.load_sibling("tracking_guard").prompt_direction(payload.get("prompt"))
    return direction is not None


def main() -> None:
    try:
        payload = json.load(sys.stdin)
        session_id = payload.get("session_id")
        if not isinstance(session_id, str) or _hook_harness.from_helper_agent(payload):
            return
        if _is_off(session_id, payload.get("cwd")) or _is_switch_prompt(payload):
            return
        notice = _session_marker.take_hidden_values_notice(session_id)
    except Exception:  # noqa: BLE001 -- a notice never breaks a prompt
        return
    if notice:
        event = payload.get("hook_event_name")
        sys.stdout.write(json.dumps({"hookSpecificOutput": {
            "hookEventName": event if isinstance(event, str) and event else "UserPromptSubmit",
            "additionalContext": notice,
        }}))


if __name__ == "__main__":
    main()
