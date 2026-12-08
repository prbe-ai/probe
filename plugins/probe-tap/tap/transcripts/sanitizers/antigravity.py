"""Antigravity `transcript_full.jsonl` steps -> Claude Code event shape.

agy (CLI 1.5.25; the App and IDE write the same file) keeps one transcript per conversation:
`~/.gemini/antigravity{,-cli,-ide}/brain/<conversation id>/.system_generated/logs/transcript_full.jsonl`,
one STEP per line, numbered by `step_index`, with an ISO `created_at`. A subagent is a
conversation of its own beside its parent's. Measured: the file is append-only, an in-chat
compaction included (it appends a SYSTEM CHECKPOINT step and keeps every earlier line).

Translation (fail closed: any other step ships nothing):

  USER_INPUT, source USER_EXPLICIT  -> CC `user`: the text inside agy's <USER_REQUEST> wrapper,
                                       never its <ADDITIONAL_METADATA> or <USER_SETTINGS_CHANGE>
  PLANNER_RESPONSE                  -> CC `assistant`: text, a tool_use per `tool_calls` entry
                                       (summary + counts), the call's usage and model
  GENERIC (a tool's result)         -> CC `user` tool_result: its size, is_error off DONE
  SYSTEM_MESSAGE at step 0 sent by another conversation
                                    -> CC `user`: a subagent's task, its first prompt
  SYSTEM_MESSAGE otherwise          -> dropped (Stop-hook reasons, "subagent gone idle")
  SYSTEM CHECKPOINT                 -> CC `system` subtype=compaction (the summary)

agy's steps carry no tool-call ids. Each call's result is the GENERIC step right after it (a
response's N calls run in order, its results at steps i+1..i+N), so a tool_use is named for the
step its result lands at (`agy-step-<n>`) and the result for its own step: the pair matches with
no state across lines. Every event's `uuid` is `agy-step-<step_index>`.

TOOL ARGUMENTS follow sanitize.py's policy: the full shell command, the first line of a path or
query, counts for file writes; tool OUTPUT never ships, only its size. REDACTION IS NOT DONE HERE:
`Journal.stage` runs `secrets.redact_event` on this output.

CANONICAL: src/probe/foundation/transcripts/sanitizers/antigravity.py; the copy under
plugins/probe-tap/tap/ is vendored by `make sync-tap-core` (tests/test_tap_core_sync.py).
"""

from __future__ import annotations

import re
from typing import Any

from .claude_code import COMMAND_MAX_LEN, usage_counts

_TOOL_SUMMARY_MAX_LEN = 200
_METADATA_MAX_LEN = 200
#: A tool's shell command, then the argument that best names what it touched (CLI 1.5, then the IDE's).
_COMMAND_KEYS = ("CommandLine", "Command")
_SUMMARY_KEYS = ("Path", "AbsolutePath", "TargetFile", "SearchPath", "Query", "Url", "Pattern", "Role", "TypeName")
#: agy's step counts -> the shared USAGE_KEYS names.
_USAGE_NAMES = {
    "input_tokens": "input_tokens",
    "output_tokens": "output_tokens",
    "cache_read_input_tokens": "cache_read_tokens",
}
#: The researcher's own words sit inside this wrapper; agy adds the other blocks.
_REQUEST = re.compile(r"<USER_REQUEST>\n?(.*?)\n?</USER_REQUEST>", re.S)
#: An unclosed one runs to the end of the text: none of it is the researcher's.
_ADDED_BLOCKS = re.compile(r"<(ADDITIONAL_METADATA|USER_SETTINGS_CHANGE)>.*?(?:</\1>|\Z)\s*", re.S)
#: A message one conversation sent another (a subagent's task): who, and what.
_MESSAGE = re.compile(r"\[Message\][^\n]*?\bsender=([0-9a-fA-F-]{36})\b[^\n]*?\bcontent=(.*?)\n?</SYSTEM_MESSAGE>", re.S)
#: A GENERIC step begins with when the tool ran; its output follows.
_RESULT_HEADER = re.compile(r"\ACreated At: [^\n]*\nCompleted At: [^\n]*\n")
#: The step status of a tool that finished.
_DONE = "DONE"


def get_step_uuid(index: int) -> str:
    """The id of the event made from step `index` (and the tool_use whose result lands there)."""
    return f"agy-step-{index}"


def get_prompt_text(content: Any) -> str:
    """A USER_INPUT's text as the researcher typed it: inside <USER_REQUEST>, else without agy's blocks."""
    if not isinstance(content, str):
        return ""
    found = _REQUEST.search(content)
    if found is not None:
        return found.group(1).strip()
    return _ADDED_BLOCKS.sub("", content).strip()


def get_task(content: Any) -> tuple[str, str] | None:
    """(the sending conversation's id, its message) of a SYSTEM_MESSAGE another conversation sent."""
    found = _MESSAGE.search(content) if isinstance(content, str) else None
    return (found.group(1).lower(), found.group(2).strip()) if found is not None else None


def get_result_text(content: Any) -> str:
    """A GENERIC step's tool output, without the times agy writes first."""
    return _RESULT_HEADER.sub("", content) if isinstance(content, str) else ""


def _get_text(value: Any, max_len: int = _METADATA_MAX_LEN) -> str:
    return value[:max_len] if isinstance(value, str) else ""


def _summarize(args: Any) -> str:
    if not isinstance(args, dict):
        return ""
    for key in _COMMAND_KEYS:
        if isinstance(args.get(key), str) and args[key]:
            return args[key][:COMMAND_MAX_LEN]
    for key in _SUMMARY_KEYS:
        value = args.get(key)
        if isinstance(value, str) and value:
            return value.splitlines()[0][:_TOOL_SUMMARY_MAX_LEN]
    return ""


def _measure(text: Any) -> tuple[int, int]:
    return (len(text), len(text.splitlines())) if isinstance(text, str) and text else (0, 0)


def _edit_stats(args: Any) -> dict | None:
    """Counts for agy's file writes and edits (never content)."""
    if not isinstance(args, dict):
        return None
    content = next((args[k] for k in ("Content", "CodeContent") if isinstance(args.get(k), str)), None)
    if content is not None:
        added_bytes, added_lines = _measure(content)
        return {"op": "write", "added_lines": added_lines, "added_bytes": added_bytes}
    old = next((args[k] for k in ("Target", "TargetContent") if isinstance(args.get(k), str)), None)
    new = next((args[k] for k in ("Replacement", "ReplacementContent") if isinstance(args.get(k), str)), None)
    if old is None and new is None:
        return None
    removed_bytes, removed_lines = _measure(old)
    added_bytes, added_lines = _measure(new)
    return {"op": "edit", "removed_lines": removed_lines, "added_lines": added_lines,
            "removed_bytes": removed_bytes, "added_bytes": added_bytes}


def _build_event(role: str, step: dict, blocks: list) -> dict:
    created = step.get("created_at")
    return {"type": role, "timestamp": created if isinstance(created, str) else None,
            "uuid": get_step_uuid(step["step_index"]), "message": {"role": role, "content": blocks}}


def _translate_planner(step: dict) -> dict | None:
    index = step["step_index"]
    blocks: list = []
    text = step.get("content")
    if isinstance(text, str) and text.strip():
        blocks.append({"type": "text", "text": text})
    calls = step.get("tool_calls") if isinstance(step.get("tool_calls"), list) else []
    for offset, call in enumerate(calls, start=1):
        call = call if isinstance(call, dict) else {}
        block: dict[str, Any] = {"type": "tool_use", "id": get_step_uuid(index + offset), "name": _get_text(call.get("name"))}
        summary = _summarize(call.get("args"))
        if summary:
            block["summary"] = summary
        stats = _edit_stats(call.get("args"))
        if stats:
            block["stats"] = stats
        blocks.append(block)
    usage = usage_counts(step, _USAGE_NAMES)
    if not blocks and usage is None:
        return None
    out = _build_event("assistant", step, blocks)
    out["inference_id"] = f"step:{index}"
    model = _get_text(step.get("model"))
    if model:
        out["message"]["model"] = model
    if usage is not None:
        out["usage"] = usage
    return out


def _translate_result(step: dict) -> dict:
    block: dict[str, Any] = {"type": "tool_result", "tool_use_id": get_step_uuid(step["step_index"]),
                             "result_bytes": len(get_result_text(step.get("content")))}
    if step.get("status") != _DONE:
        block["is_error"] = True
    return _build_event("user", step, [block])


def sanitize_event(event: Any) -> Any:
    """One agy transcript step -> a CC-shaped event, or None to drop it."""
    if not isinstance(event, dict):
        return None
    index = event.get("step_index")
    if not isinstance(index, int) or isinstance(index, bool) or index < 0:
        return None
    kind, source = event.get("type"), event.get("source")
    if kind == "USER_INPUT":
        text = get_prompt_text(event.get("content")) if source == "USER_EXPLICIT" else ""
        return _build_event("user", event, [{"type": "text", "text": text}]) if text else None
    if kind == "PLANNER_RESPONSE":
        return _translate_planner(event)
    if kind == "GENERIC":
        return _translate_result(event)
    if kind == "SYSTEM_MESSAGE" and index == 0:
        task = get_task(event.get("content"))
        return _build_event("user", event, [{"type": "text", "text": task[1]}]) if task and task[1] else None
    if kind == "CHECKPOINT":
        summary = event.get("content")
        created = event.get("created_at")
        out = {"type": "system", "subtype": "compaction", "timestamp": created if isinstance(created, str) else None,
               "uuid": get_step_uuid(index)}
        if isinstance(summary, str) and summary:
            out["content"] = summary
        return out
    return None
