"""Sanitize Claude Code transcript events before shipping.

What we ship: the *conversation* — user prompts, assistant text + thinking,
plus a one-line marker for each tool call. Everything else is noise:
  - Anthropic API metadata (per-TTL cache breakdowns, service tier, request
    ids, big base64 signature blobs on thinking blocks). Since tap 0.9.11 an
    assistant event keeps the message id and the four token counts, as
    `inference_id` and `usage`.
  - CC-internal bookkeeping events:
      * `stop_hook_summary`, `turn_duration` (system subtypes)
      * `file-history-snapshot` (75% of payload weight; pure backup metadata)
      * `last-prompt`, `ai-title`, `permission-mode` (UI / mode plumbing)
      * the copies of each model request (`api-request-blob` and its family,
        since tap 0.10.113) and every other type on `_DROP_EVENT_TYPES`
  - Every top-level field not on `_KEEP_TOP_LEVEL`: the per-event copies of
    `cwd`, `gitBranch`, `sessionId` (already on the doc), CC plumbing, and
    `toolUseResult` (CC's second copy of every tool's OUTPUT).
  - Empty `thinking: ""` blocks (assistant turns where the model didn't
    surface any reasoning text — the empty block carries no content).
  - Full tool_use `input` args EXCEPT Bash's `command` (the full
    old_string/new_string of an Edit, the search/replace bodies, …)
  - Full tool_result `content` (file contents, command output, search
    results — usually the single largest chunk of any session payload)
  - Pasted image bytes, and any content block or attachment type this file
    does not name.
  - What a command the RESEARCHER ran printed (tap 0.9.13): a `!command`'s
    `<bash-stdout>`/`<bash-stderr>` and a local slash command's
    `<local-command-stdout>`/`<local-command-stderr>` keep their tags, and
    the text inside becomes OUTPUT_WITHHELD (`withhold_output`).
  - A loaded skill's body: the `isMeta` user turn Claude Code injects when a
    skill fires, starting "Base directory for this skill:" (tap 0.9.13), or
    naming the tool call that put it there (tap 0.10.114).
  - What a hook printed: its size stays (`_trim_hook_output`), and Claude
    Code's `<system-reminder>`s inside a user turn go (tap 0.10.114).

ALLOW-LISTS, NOT DENY-LISTS (tap 0.9.10). The consent screen promises that file
contents, command output and search results are not sent
(`app/assistant/product.md`, held by `dashboard/src/lib/capture-disclosure.test.ts`).
Three deny-lists broke that promise by letting through whatever they did not
name: the top-level `toolUseResult` (stdout/stderr, `originalFile`, whole edit
bodies — 54% of the sanitized bytes of one measured 12.9 MB session), the
`file` / `edited_text_file` / `nested_memory` attachments, and every content
block type Claude Code added after this file was written. Claude Code keeps
adding fields (`wireToolInputs`, an attachment's `rendered` text, a
`prompt_snapshot` of the whole system prompt), so each level now names what
ships and drops the rest:
  - event types         `_CONVERSATION_KEYS`: only these carry text, each
                        under its own keys; any other type ships at most its
                        identity (tap 0.10.113)
  - system subtypes     `_TEXT_SYSTEM_SUBTYPES`: only these carry text (tap
                        0.10.114)
  - top-level keys      `_KEEP_TOP_LEVEL`
  - `message` keys      `_KEEP_MESSAGE`
  - content blocks      text, thinking, tool_use, tool_result, image
                        (a placeholder); any other type ships as
                        `{"type": <type>, "dropped": true}`
  - attachment types    `_KEEP_ATTACHMENTS`, each with its own key list

THE OUTPUT IS A CONTRACT: `probe-events-1.schema.json` beside this file
describes what all five sanitizers emit, and
`tests/test_probe_events_contract.py` holds them to it. An assistant event
also carries `inference_id` (Anthropic's message id) and `usage` (the four
token counts in USAGE_KEYS), lifted out of `message` rather than copied.

REDACTION IS NOT DONE HERE. `Journal.stage` and the legacy
`transcript.build_batch_body` run `secrets.redact_event` on this output, so a credential in a prompt or
a shell command is replaced before the event joins a batch. It lives there, not
here, because all three lanes (this one, Codex, pi) and all three producers
(the live daemon, the reconciler, the importer) converge on that one function.
Do not add a second redactor to this module.

We KEEP enough of each tool block to reconstruct what happened:
  - tool_use:    type, id, name, summary — the FULL command for Bash
                 (shell lines are a session's method section; capped at
                 _COMMAND_MAX_LEN), first line of path/pattern/etc for the rest
  - tool_result: type, tool_use_id, is_error (only when truthy), result_bytes

`sanitize_event(event)` returns:
  - None        → drop the event entirely (CC bookkeeping with no content)
  - dict        → trimmed copy with the noise fields removed
                  (also for input that isn't a dict: a line of bare text names
                  no type, so nothing says it may be sent)

CANONICAL: src/probe/foundation/transcripts/sanitizers/claude_code.py — the copy under
plugins/probe-tap/tap/ is vendored by `make sync-tap-core` and must
stay byte-identical (tests/test_tap_core_sync.py guards it). Edit the
canonical file, never the plugin copy.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, NamedTuple

# Top-level event types to drop entirely: Claude Code's own bookkeeping, with no
# conversational content. A type missing here still ships no text
# (`_CONVERSATION_KEYS`), only its identity. `api-request-blob` holds what was put
# in front of the model: system reminders, the person's CLAUDE.md, hook output.
_DROP_EVENT_TYPES: frozenset[str] = frozenset({
    "agent-name",
    "ai-title",
    "api-request",
    "api-request-blob",
    "api-request-route",
    "api-request-shape",
    "artifact-autoreact-ledger",
    "artifact-comment-monitor",
    "atis-latch",
    "bridge-session",
    "call-started",
    "cost-state",
    "custom-title",
    "data-flow-incomplete",
    "data-flow-records",
    "derived-from",
    "file-history-delta",
    "file-history-snapshot",
    "frame-link",
    "history-suppression",
    "last-prompt",
    "mode",
    "permission-mode",
    "pr-link",
    "session-owner",
    "tools-used",
})

# What any event may ship: which one it is, and when.
_IDENTITY_KEYS: frozenset[str] = frozenset({"type", "uuid", "parentUuid", "timestamp"})
# The only event types that carry text, and the keys each carries beside its
# identity. `queue-operation` is a prompt typed while the agent was busy.
_CONVERSATION_KEYS: dict[str, frozenset[str]] = {
    "user": frozenset({"message", "isCompactSummary", "logicalParentUuid"}),
    "assistant": frozenset({"message", "logicalParentUuid"}),
    "system": frozenset({"subtype", "content", "logicalParentUuid"}),
    "queue-operation": frozenset({"content"}),
    "attachment": frozenset({"attachment", "logicalParentUuid"}),
}

# `attachment` events are harness plumbing that CC injects around the
# conversation: 12,217 events and 11.5 MB across ten measured sessions, none of
# which produce a single character of indexed text (the renderer has no case
# for them). Most are hook output, registry dumps and reminders; the rest carry
# FILE CONTENT -- `file` and `nested_memory` (a whole file or CLAUDE.md),
# `edited_text_file` (a snippet of the edited file), `instructions`, and
# `prompt_snapshot` (the whole system prompt). It used to be a deny-list "so a
# type we have not seen still ships", and that is exactly how the file-bearing
# ones shipped.
#
# ALLOW-LIST, and per type an allow-list of its keys, so a kept type that grows
# a content field later still ships only what is named here. Each entry was
# checked against real transcripts (Claude Code 2.x, 2026-10) for its key set.
# An attachment of any other type drops the whole event.
_KEEP_ATTACHMENTS: dict[str, tuple[str, ...]] = {
    # Which files were in context when a compaction ran: a path, never content.
    # Observed keys: type, filename, displayPath.
    "compact_file_reference": ("filename", "displayPath"),
}

# Top-level fields that ship, on the types that may carry them
# (`_CONVERSATION_KEYS`). Everything else on an event is dropped: the
# per-event copies of cwd / gitBranch / sessionId (already on the doc), CC
# plumbing (promptId, entrypoint, userType, version, slug, requestId, ...),
# `toolUseResult`, and whatever Claude Code adds next.
#
# Each key is here because something reads it:
#   type, subtype       engine `transcript_render._render_event` dispatches on
#                       them; `compact_boundary` is counted and segmented on
#                       (`claude_code._count_compactions`, extraction)
#   message             the conversation (its own allow-list below)
#   content             engine renders a top-level string `content` for system
#                       events and queue operations, and reads the first
#                       event's for the document preview (strings only)
#   isCompactSummary    engine labels it COMPACTION SUMMARY instead of USER
#   timestamp           engine's session-complete check reads it
#   uuid, parentUuid,   identity and order: the only link from one event to
#   logicalParentUuid   the one before it (logicalParentUuid carries that link
#                       across a compaction boundary)
#   attachment          the payload of a kept attachment (filtered above)
#
# `toolUseResult` is CC's SECOND copy of every tool's output (stdout/stderr,
# `originalFile`, whole edit bodies). The tool_result block below already
# carries its size; nothing in research-os or the engine reads the field.
#
# Each key maps to the JSON types it may hold (probe-events-1.schema.json): a
# value of any other type is dropped, so a key that is named still cannot carry
# an unnamed payload. Every real CC 2.x line checked (2026-10) conforms.
_NULL = type(None)
_KEEP_TOP_LEVEL: dict[str, tuple[type, ...]] = {
    "type": (str,),
    "subtype": (str,),
    "message": (dict,),
    "content": (str,),
    "isCompactSummary": (bool,),
    "timestamp": (str,),
    "uuid": (str,),
    "parentUuid": (str, _NULL),
    "logicalParentUuid": (str, _NULL),
    "attachment": (dict,),
}

# Fields inside `message` that ship. role + content are the conversation;
# stop_reason is rendered for non-default stops (`[stop: max_tokens]`); model
# says which model wrote the turn. Dropped: Anthropic's API metadata (type,
# stop_sequence, stop_details, service tier, ...) and CC's per-request
# bookkeeping (`container`, `context_management`, and `input_transformations`,
# a list of file paths with reasons). `id` and `usage` are lifted out of the
# message instead, as `inference_id` and `usage` (see sanitize_event).
_KEEP_MESSAGE: dict[str, tuple[type, ...]] = {
    "role": (str,),
    "content": (str, list),
    "model": (str,),
    "stop_reason": (str, _NULL),
}

#: The one token-usage shape every sanitizer emits, as `usage` on an assistant
#: event, whatever its harness calls the counts. Non-negative ints; a count the
#: harness did not report is absent, never 0. PUBLIC because pi_sanitize maps
#: its own names onto it.
USAGE_KEYS: tuple[str, ...] = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)

#: `origin` on an event a researcher's own shell command produced (pi's `!`
#: bashExecution, Kimi's shell mode), so no reader takes it for model output.
#: The only value probe-events/1 defines. PUBLIC for pi_sanitize / kimi_sanitize.
ORIGIN_USER_SHELL = "user_shell"

# What a command the RESEARCHER ran printed, which Claude Code keeps as
# conversation text rather than as a tool result: a `!command` (bash mode) is a
# user turn `<bash-stdout>…</bash-stdout><bash-stderr>…</bash-stderr>`, and a
# local slash command (`/model`, `/cost`, `/context`, `/exit`'s "Bye!")
# prints `<local-command-stdout>…</local-command-stdout>` on a user turn or in
# a `system` `local_command` event's `content`. Across this devbox's Claude
# Code transcripts (2026-10-06): 444 user turns and 68 system events carried
# local-command output, 7 user turns a `!command`'s. The consent screen says
# command output is not sent (app/assistant/product.md); through tap 0.9.12
# it was. The tags stay, so a reader still sees that the command printed and
# how much; the text inside does not (`withhold_output`).
_OUTPUT_TAG_NAMES = ("bash-stdout", "bash-stderr", "local-command-stdout", "local-command-stderr")
_OUTPUT_TAG = re.compile(r"<(/?)(" + "|".join(_OUTPUT_TAG_NAMES) + r")>")

#: What replaces withheld command output, in every sanitizer that withholds
#: some (here, and codex_sanitize for Codex's `!command`): its size in
#: characters, comma-grouped. Empty output stays empty. PUBLIC for
#: codex_sanitize; one format, so a reader matches one string.
OUTPUT_WITHHELD = "[output not sent: {:,} chars]"

# When a skill fires, Claude Code injects its whole SKILL.md as an `isMeta`
# user turn starting with this line (313 of them on this devbox, 2026-10-06).
# It is a file's content, not something anyone said: the engine already drops
# any user text with this line when rendering (transcript_render
# `_INJECTED_DOCUMENT`), so it was uploaded and never read. Since tap 0.9.13
# it is not uploaded.
_SKILL_BODY_PREFIX = "Base directory for this skill:"
# A skill that ships with Claude Code has no such line. Its row names the tool
# call that put it in the chat (`sourceToolUseID`), as whatever a tool puts there
# does. Only Claude Code's short note about a skill already loaded stays (213
# characters at most, seen 2026-12-23).
_SKILL_NOTE = re.compile(r"\s*(?:\(Re-invocation of |Skill \S+ was loaded earlier)[^\n]{0,300}\Z")

# What a hook printed, as Claude Code opens it (2.0-2.1): "Stop hook feedback:",
# "PostToolUse:Bash hook additional context: ", 'Stop hook blocking error from
# command "x": '. On a row of its own (`isMeta`), or inside a `<system-reminder>`.
# The match ends before the command, which can hold anything.
_HOOK_OUTPUT = (
    r"\s*[^\s<]{1,200} hook (?:feedback|blocking error|error|additional context"
    r"|(?:stopped|prevented) continuation)\b(?: from command)?:?"
)
_HOOK_ROW = re.compile(_HOOK_OUTPUT)
_HOOK_REMINDER = re.compile("<system-reminder>" + _HOOK_OUTPUT)
_REMINDER_END = "</system-reminder>"
_WHOLE_HOOK_REMINDER = re.compile(f"({_HOOK_REMINDER.pattern})(.*?){_REMINDER_END}", re.DOTALL)
# The row Claude Code writes when a Stop hook wakes the agent: its own, though not marked so.
_HOOK_WAKE = re.compile(
    r"\s*<task-notification>\s*<summary>[^<\n]{1,200} hook feedback</summary>\s*</task-notification>\s*"
    + _HOOK_REMINDER.pattern
)
#: Claude Code's words to the agent inside a person's turn: no reader shows them.
_REMINDER = re.compile(r"<system-reminder>.*?</system-reminder>", re.DOTALL)

# `system` events with these subtypes have no content — drop entirely.
# stop_hook_summary  = CC's per-hook timing/output; pure bookkeeping.
# turn_duration      = how long a turn took; pure bookkeeping.
_DROP_SYSTEM_SUBTYPES: frozenset[str] = frozenset({
    "stop_hook_summary",
    "turn_duration",
})

# The `system` subtypes whose text ships: Claude Code's own notes in the chat, and
# `local_command`, whose output is withheld. Any other says only which it is
# (`post_tool_hook_feedback` is a hook's output, `file_snapshot` holds files).
_TEXT_SYSTEM_SUBTYPES: frozenset[str] = frozenset({
    "away_summary",
    "bridge_status",
    "compact_boundary",
    "informational",
    "local_command",
    "model_refusal_fallback",
    "permission_retry",
    "scheduled_task_fire",
})

# When summarizing a tool_use's `input`, pick the FIRST key from this list
# that holds a non-empty string. Order matches "most identifying" per tool:
#   command     — Bash (the actual shell line)
#   file_path   — Read / Edit / Write / NotebookEdit
#   pattern     — Grep / Glob (the search expression — more identifying than path)
#   url         — WebFetch
#   query       — WebSearch / search-style MCP tools
#   path        — generic fallback for tools that name it `path` (lower than
#                 pattern so Grep is summarized by what it searches for)
#   description — last-resort fallback for tools whose schema we don't know
_TOOL_SUMMARY_KEYS: tuple[str, ...] = (
    "command",
    "file_path",
    "pattern",
    "url",
    "query",
    "path",
    "description",
)

# Hard cap on the summary length so a runaway one-line value (e.g. a
# minified script jammed onto one line) can't bloat payloads on its own.
_TOOL_SUMMARY_MAX_LEN = 200

# `command` is the exception to first-line-only (decided 2026-08-13, session
# digests review): a data-processing session's method IS its shell commands,
# and heredoc/inline-script bodies were exactly what first-line summaries
# dropped. The full command ships — outputs still never do — under its own,
# larger cap so a pathological one-liner can't bloat a batch.
#: PUBLIC because the Codex and pi sanitizers import it. It used to be
#: redeclared in each of them, with codex_sanitize.py carrying the comment
#: "Parity with cc-tap's sanitize.py" -- a decision written down three times is
#: a decision that drifts. One definition, three importers.
COMMAND_MAX_LEN = 4000
_COMMAND_MAX_LEN = COMMAND_MAX_LEN  # backwards-compatible local alias

#: A URL is a reference and costs nothing to keep; anything longer is not a
#: URL. Same bound as codex_sanitize.MAX_IMAGE_URL and kimi's media URLs.
_MAX_IMAGE_URL = 2048
#: Cap for a metadata string copied out of a block: a media type, the name of
#: a dropped block type.
_METADATA_MAX_LEN = 128

# The session's NAME as Claude Code shows it (the terminal tab), from the two
# lines it re-appends to the transcript every few turns: `custom-title` (the
# researcher's own /rename) and `ai-title` (the title Claude Code writes after
# the first exchange). The name never rides a batch: `Journal.stage` keeps it on
# the session's state and `Journal.send_title` sends it to its own door. (The
# lines themselves are on _DROP_EVENT_TYPES.)
_TITLE_KEYS: dict[str, str] = {"custom-title": "customTitle", "ai-title": "aiTitle"}
#: Bound on a shipped title, applied AFTER redaction (`Journal.send_title`), so a
#: cut never splits a credential the redactor would have recognised whole.
#: Claude Code's titles are a few words; a longer one is a /rename typed by hand.
TITLE_MAX_LEN = 200
#: Bound on a title as read and kept, before redaction: room for a credential
#: that straddles TITLE_MAX_LEN, and a cap on what one line can make us hold.
TITLE_READ_MAX_LEN = 4 * TITLE_MAX_LEN
# What a terminal puts in front of the name, never part of it: a status marker
# such as `[DONE]`, and Claude Code's own busy/idle glyphs.
_TITLE_PREFIX = re.compile(r"^(?:\s*(?:\[done\]|[✳✻✽✶✢⠀-⣿]))+\s*", re.IGNORECASE)


def clean_title(value: Any) -> str | None:
    """`value` as a one-line display name, or None when nothing is left."""
    if not isinstance(value, str):
        return None
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())
    text = _TITLE_PREFIX.sub("", text).strip()
    return text[:TITLE_READ_MAX_LEN] or None


def session_title(event: Any) -> tuple[str, bool] | None:
    """`(title, chosen_by_researcher)` from a title line, else None. A /rename
    (`custom-title`) is the researcher's choice and outranks the generated one."""
    if not isinstance(event, dict):
        return None
    key = _TITLE_KEYS.get(event.get("type")) if isinstance(event.get("type"), str) else None
    title = clean_title(event.get(key)) if key else None
    return None if title is None else (title, event["type"] == "custom-title")


def sanitize_event(event: Any) -> Any:
    """Trim a transcript event to ship only the conversation, not metadata.

    Returns None for events that should be dropped entirely.
    """
    # What does not say what it is cannot be put on any allow-list
    # (probe-events/1 requires `type`). Every real CC line has one.
    ev_type = event.get("type") if isinstance(event, dict) else None
    if not isinstance(ev_type, str) or ev_type in _DROP_EVENT_TYPES:
        return None

    # Drop CC-internal system events with no content value.
    subtype = event.get("subtype") if isinstance(event.get("subtype"), str) else None
    if ev_type == "system" and subtype in _DROP_SYSTEM_SUBTYPES:
        return None

    # A loaded skill's body is a file, not a turn (see _SKILL_BODY_PREFIX).
    is_meta = event.get("isMeta") is True
    if ev_type == "user" and is_meta and _is_skill_body(event):
        return None

    keys = _IDENTITY_KEYS | _CONVERSATION_KEYS.get(ev_type, frozenset())
    if ev_type == "system" and subtype not in _TEXT_SYSTEM_SUBTYPES:
        keys -= {"content"}
    out = {k: v for k, v in event.items() if k in keys and isinstance(v, _KEEP_TOP_LEVEL[k])}

    # An attachment ships only when its type is on _KEEP_ATTACHMENTS, and then
    # only that type's named keys.
    if ev_type == "attachment":
        attachment = _sanitize_attachment(event.get("attachment"))
        if attachment is None:
            return None
        out["attachment"] = attachment

    # Command output arrives on the user and system channels only; an
    # assistant's text is the model's own words and is left as written.
    withhold = out["type"] != "assistant"
    if withhold and "content" in out:
        out["content"] = _trim_hook_output(withhold_output(out["content"]), is_own=ev_type == "system")

    msg = out.get("message")
    if isinstance(msg, dict):
        msg_out = {k: v for k, v in msg.items() if isinstance(v, _KEEP_MESSAGE.get(k, ()))}
        content = msg_out.get("content")
        if isinstance(content, list):
            sanitized_blocks = [_sanitize_block(b) for b in content]
            # Drop blocks that came back as None (empty thinking, etc).
            msg_out["content"] = [b for b in sanitized_blocks if b is not None]
            if withhold:
                for block in msg_out["content"]:
                    if block.get("type") == "text":
                        block["text"] = _trim_user_text(block["text"], is_own=is_meta)
        elif withhold and isinstance(content, str):
            msg_out["content"] = _trim_user_text(content, is_own=is_meta)
        out["message"] = msg_out
        if out["type"] == "assistant":
            # One model call (Anthropic's message id) and what it cost. Claude
            # Code writes one line per content block of a call, every line
            # carrying the same id, and a usage snapshot that only grows: a
            # reader groups by `inference_id` and keeps the LAST usage.
            inference = msg.get("id")
            if isinstance(inference, str) and inference:
                out["inference_id"] = inference[:_METADATA_MAX_LEN]
            usage = usage_counts(msg.get("usage"), {k: k for k in USAGE_KEYS})
            if usage:
                out["usage"] = usage

    return out


def usage_counts(source: Any, names: dict[str, str]) -> dict[str, int] | None:
    """`source`'s token counts under the USAGE_KEYS names, or None if it has
    none. `names` maps each of ours to the harness's own key. Only the four
    counts: service tier, per-TTL cache breakdowns, iterations, cost and
    whatever else a provider adds stay on the machine."""
    if not isinstance(source, dict):
        return None
    out: dict[str, int] = {}
    for ours in USAGE_KEYS:
        value = source.get(names.get(ours, ""))
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            out[ours] = value
    return out or None


class CallModels:
    """One transcript file's models of the calls whose usage line is still to come.

    Codex and Kimi Code write a call's usage on a line that does not name the
    model; an earlier line of the SAME file does (Codex's `turn_context`,
    Kimi's `llm.request`). The sanitizers remember the model here and drop it
    when the usage arrives. The journal keeps one per session, saved with the
    session's cursor (`session_journal`), so a restart loses nothing; only a
    call whose usage never comes stays, and LIMIT bounds those."""

    LIMIT = 256
    KEY_CHARS = 200

    def __init__(self, saved: Any = None) -> None:
        self._models: dict[str, str] = {}
        #: Moves on every change, so a reader copies the models only when they changed (`stage`).
        self.version = 0
        if isinstance(saved, dict):
            for key, model in saved.items():
                if isinstance(key, str) and isinstance(model, str) and key and model:
                    self.remember(key, model)

    def remember(self, key: str, model: str) -> None:
        key, model = key[: self.KEY_CHARS], model[: self.KEY_CHARS]
        if self._models and next(reversed(self._models)) == key and self._models[key] == model:
            return  # already the newest, unchanged: a repeated request copies nothing (`stage`)
        self._models.pop(key, None)
        self._models[key] = model
        self.version += 1
        while len(self._models) > self.LIMIT:
            del self._models[next(iter(self._models))]

    def get(self, key: str) -> str | None:
        return self._models.get(key[: self.KEY_CHARS])

    def forget(self, key: str) -> None:
        if self._models.pop(key[: self.KEY_CHARS], None) is not None:
            self.version += 1

    def snapshot(self) -> dict[str, str]:
        return dict(self._models)


_CALL_MODELS: ContextVar[CallModels | None] = ContextVar("probe_call_models", default=None)


@contextmanager
def call_models(models: CallModels) -> Iterator[CallModels]:
    """Sanitize the lines of one file with `models` as its memory (the journal
    reads one file at a time; outside this, a usage line names no model)."""
    token = _CALL_MODELS.set(models)
    try:
        yield models
    finally:
        _CALL_MODELS.reset(token)


def active_call_models() -> CallModels | None:
    """The file memory `call_models` set, or None."""
    return _CALL_MODELS.get()


def output_withheld(size: int) -> str:
    """OUTPUT_WITHHELD for `size` characters, or "" when there were none."""
    return OUTPUT_WITHHELD.format(size) if size > 0 else ""


_TASK_NOTIFICATION = re.compile(r"<task-notification>(.*?)(?:</task-notification>|\Z)", re.DOTALL)
_TASK_EVENT = re.compile(r"<event>(.*?)(?:</event>|\Z)", re.DOTALL)


def _withhold_task_events(text: str) -> str:
    """Inside a `<task-notification>`, each `<event>` body (a Monitor's output
    lines, a watcher's report) becomes its size; the rest of the notice stays.
    Only inside a notification: an `<event>` a researcher types is their own."""
    if "<task-notification>" not in text:
        return text

    def notification(block: re.Match[str]) -> str:
        inner = _TASK_EVENT.sub(
            lambda e: f"<event>{output_withheld(len(e.group(1)))}</event>", block.group(1)
        )
        closed = block.group(0).endswith("</task-notification>")
        return f"<task-notification>{inner}" + ("</task-notification>" if closed else "")

    return _TASK_NOTIFICATION.sub(notification, text)


def withhold_output(text: str) -> str:
    """`text` with the inside of every command-output tag replaced by its size.

    `<bash-stdout>(1,234 characters)</bash-stdout><bash-stderr></bash-stderr>` becomes
    `<bash-stdout>[output not sent: 1,234 chars]</bash-stdout><bash-stderr></bash-stderr>`.

    FAIL-CLOSED, because output can contain the tags themselves (a `!cat` of a
    transcript, a grep of this repo), and pairing tags naively would then ship
    the output after the first fake close tag. So everything from the FIRST
    output open tag to the LAST output close tag (to the end of the text when
    an open tag is never closed) ships as tags and size markers only: each
    open tag starts a span that only its own close tag ends, and any text
    between spans, which only a faked tag puts there, is counted into the span
    before it and never shipped. Real Claude Code lines have none. One linear
    pass over the tags: a pasted log full of them costs no more than its length.
    """
    text = _withhold_task_events(text)
    tags = list(_OUTPUT_TAG.finditer(text))
    opens = [m for m in tags if not m.group(1)]
    if not opens:
        # A lone close tag is a researcher writing about the tag, not output
        # (Claude Code never splits an output turn across blocks).
        return text
    start = opens[0].start()
    closes = [m for m in tags if m.group(1)]
    end = closes[-1].end() if closes and closes[-1].start() > opens[-1].start() else len(text)
    spans: list[list[Any]] = []  # [tag name, characters withheld]
    current: str | None = None  # the tag whose span is open
    cursor = start  # first character not yet counted
    for m in tags:
        if m.start() < start or m.end() > end:
            continue
        closing, name = m.group(1), m.group(2)
        if current is None and not closing:
            if spans:
                spans[-1][1] += m.start() - cursor
            spans.append([name, 0])
            current, cursor = name, m.end()
        elif closing and name == current:
            spans[-1][1] += m.start() - cursor
            current, cursor = None, m.end()
    spans[-1][1] += end - cursor
    withheld = "".join(f"<{name}>{output_withheld(size)}</{name}>" for name, size in spans)
    return text[:start] + withheld + text[end:]


def _replace_reminders(pattern: re.Pattern[str], replacement: Any, text: str) -> str:
    """`pattern.sub` up to the last closing tag: past it no tag closes, and looking for an end from each is slow."""
    end = text.rfind(_REMINDER_END) + len(_REMINDER_END)
    return pattern.sub(replacement, text[:end]) + text[end:] if _REMINDER_END in text else text


def _trim_hook_output(text: str, *, is_own: bool) -> str:
    """`text` with what a hook printed replaced by its size. In a row of Claude Code's own (`is_own`) that runs to
    the last reminder's end, since the output can hold that tag, or to the row's; elsewhere a person may have
    typed what stands outside the tags, so only what is inside each goes."""
    if is_own and (row := _HOOK_ROW.match(text)):
        return f"{row.group(0)} {output_withheld(len(text) - row.end())}"
    if not is_own and not _HOOK_WAKE.match(text):
        return _replace_reminders(
            _WHOLE_HOOK_REMINDER, lambda m: f"{m[1]} {output_withheld(len(m[2]))}{_REMINDER_END}", text)
    reminder = _HOOK_REMINDER.search(text)
    if reminder is None:
        return text
    end = text.rfind(_REMINDER_END)
    end = end if end >= reminder.end() else len(text)
    return f"{text[:reminder.end()]} {output_withheld(end - reminder.end())}{text[end:]}"


def _trim_user_text(text: str, *, is_own: bool) -> str:
    """A user turn's text without what a command or a hook printed, and without Claude Code's reminders."""
    return _replace_reminders(_REMINDER, " ", _trim_hook_output(withhold_output(text), is_own=is_own))


def _is_skill_body(event: dict) -> bool:
    """True when an `isMeta` user turn's text is a skill's: its SKILL.md, or what a tool call put in the chat."""
    message = event.get("message")
    if not isinstance(message, dict):
        return False
    content = message.get("content")
    if isinstance(content, str):
        texts: list[Any] = [content]
    elif isinstance(content, list):
        texts = [b.get("text") for b in content if isinstance(b, dict) and b.get("type") == "text"]
    else:
        return False
    texts = [t for t in texts if isinstance(t, str)]
    if any(t.lstrip().startswith(_SKILL_BODY_PREFIX) for t in texts):
        return True
    return isinstance(event.get("sourceToolUseID"), str) and not all(map(_SKILL_NOTE.match, texts))


def _sanitize_attachment(attachment: Any) -> dict[str, Any] | None:
    """A kept attachment's named keys, or None to drop the event."""
    if not isinstance(attachment, dict):
        return None
    kind = attachment.get("type")
    keys = _KEEP_ATTACHMENTS.get(kind) if isinstance(kind, str) else None
    if keys is None:
        return None
    out: dict[str, Any] = {"type": kind}
    for key in keys:
        value = attachment.get(key)
        if isinstance(value, str) and value:
            out[key] = value[:_TOOL_SUMMARY_MAX_LEN]
    return out


def _summarize_tool_input(value: Any) -> str:
    """The most informative input field, capped. Empty string if no
    recognized key exists.

    `command` keeps its FULL text (multi-line — provenance for the digest
    pipeline); every other key is first-line-only as before."""
    if not isinstance(value, dict):
        return ""
    for key in _TOOL_SUMMARY_KEYS:
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate:
            if key == "command":
                return candidate[:_COMMAND_MAX_LEN]
            first_line = candidate.splitlines()[0]
            return first_line[:_TOOL_SUMMARY_MAX_LEN]
    return ""


def _edit_stats(name: str, value: dict) -> dict[str, Any] | None:
    """Deterministic shape-of-the-change facts for a file-mutating tool.

    WHY THIS EXISTS. `command` already ships in full because a session's shell
    commands are its method section. Edit and Write are the same claim and got
    the opposite treatment: measured over a real 1,660-call session, Edit keeps
    7.3% of its input and Write keeps 2.2% — the file path and nothing else.
    Anything that then reads the change (a teammate's agent, search) can only
    RECALL content the tap deleted. Reconstructed diffs are the worst of both
    worlds: they cost tokens, they cannot be trusted, and the real numbers were
    free at capture time.

    So compute the change instead of describing it. These are COUNTS, never
    content — no new bytes of the user's code leave the machine, which keeps
    this a compaction of what we already shipped rather than a widening of it.
    """
    file_path = value.get("file_path") or value.get("notebook_path")
    if not isinstance(file_path, str) or not file_path:
        return None

    def _measure(text: Any) -> tuple[int, int]:
        if not isinstance(text, str) or not text:
            return 0, 0
        return len(text), len(text.splitlines())

    if name in ("Edit", "NotebookEdit"):
        old_b, old_l = _measure(value.get("old_string") or value.get("new_source"))
        new_b, new_l = _measure(value.get("new_string") or value.get("new_source"))
        stats: dict[str, Any] = {
            "op": "edit",
            "removed_lines": old_l,
            "added_lines": new_l,
            "removed_bytes": old_b,
            "added_bytes": new_b,
        }
        if value.get("replace_all"):
            stats["replace_all"] = True
        return stats

    if name == "Write":
        by, ln = _measure(value.get("content"))
        return {"op": "write", "added_lines": ln, "added_bytes": by}

    if name == "MultiEdit":
        edits = value.get("edits")
        if isinstance(edits, list):
            old_b = sum(_measure(e.get("old_string"))[0] for e in edits if isinstance(e, dict))
            new_b = sum(_measure(e.get("new_string"))[0] for e in edits if isinstance(e, dict))
            old_l = sum(_measure(e.get("old_string"))[1] for e in edits if isinstance(e, dict))
            new_l = sum(_measure(e.get("new_string"))[1] for e in edits if isinstance(e, dict))
            return {
                "op": "edit",
                "edits": len(edits),
                "removed_lines": old_l,
                "added_lines": new_l,
                "removed_bytes": old_b,
                "added_bytes": new_b,
            }
    return None


# NOT ADDED, deliberately: a fallback digest of small scalar args for tools with
# no recognized summary key (3.1% of Claude Code calls, 257 lines of one real
# Codex session, and every MCP tool structurally). It would ship actual argument
# VALUES, and this file already made the opposite call — see
# test_tool_use_unknown_schema_has_no_summary_key: "ship with no summary at all,
# rather than us guessing and leaking a random arg". Those calls stay a bare tool
# name until someone decides to relax that policy on purpose.


def _result_size(content: Any) -> int | None:
    """Character count of a tool result, or None when there is nothing to size.

    Walks the block shapes Anthropic actually sends: a bare string, or a list
    of content blocks whose text parts carry the payload.
    """
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        total = 0
        for part in content:
            if isinstance(part, str):
                total += len(part)
            elif isinstance(part, dict):
                text = part.get("text")
                if isinstance(text, str):
                    total += len(text)
        return total
    return None


def _sanitize_block(block: Any) -> Any:
    """Per-content-block sanitization.

    text       → type + text (it's the conversation).
    thinking   → type + thinking; the signature (huge base64 model state)
                 goes, and an empty/whitespace block returns None so the
                 caller drops it.
    tool_use   → drop input, keep id+name + summary + compacted change stats.
    tool_result→ drop content, keep tool_use_id + is_error + size of the result.
    image      → media type and encoded size, never the bytes (a remote
                 http(s) URL is kept: a pointer, not content).
    other      → `{"type": <type>, "dropped": true}`. It used to be forwarded
                 unchanged "for forward-compat", which is how a new block type
                 carrying a document or a search result would have shipped.
                 The renderer has no case for an unknown block, so nothing
                 that was indexed is lost; the marker records that it was here.
    non-dict   → None (dropped; nothing renders a non-dict block).
    """
    if not isinstance(block, dict):
        return None

    btype = block.get("type")

    if btype == "text":
        text = block.get("text")
        return {"type": "text", "text": text if isinstance(text, str) else ""}

    if btype == "thinking":
        thinking_text = block.get("thinking")
        if not isinstance(thinking_text, str) or not thinking_text.strip():
            # Empty thinking blocks add zero signal but inflate payload + chunks.
            return None
        return {"type": "thinking", "thinking": thinking_text}

    if btype == "tool_use":
        name = block.get("name") or "tool"
        inp = block.get("input")
        out: dict[str, Any] = {
            "type": "tool_use",
            "id": _id_or_none(block.get("id")),
            "name": _id_or_none(block.get("name")),
        }
        summary = _summarize_tool_input(inp)
        if summary:
            out["summary"] = summary
        if isinstance(inp, dict):
            stats = _edit_stats(name, inp)
            if stats:
                out["stats"] = stats
        return out

    if btype == "tool_result":
        out = {"type": "tool_result", "tool_use_id": _id_or_none(block.get("tool_use_id"))}
        if block.get("is_error"):
            out["is_error"] = True
        # SIZE, not content. "ok" alone cannot distinguish a grep that found
        # nothing from one that found four hundred matches, and that difference
        # is most of what a result means once the body is gone. A count is not
        # a payload, so this stays a compaction rather than a new egress path.
        size = _result_size(block.get("content"))
        if size is not None:
            out["result_bytes"] = size
        return out

    if btype == "image":
        return _image_placeholder(block.get("source"))

    name = btype[:_METADATA_MAX_LEN] if isinstance(btype, str) and btype else "unknown"
    return {"type": name, "dropped": True}


def _id_or_none(value: Any) -> str | None:
    """An id or a tool name, as probe-events/1 types it: a capped string, or
    None when Claude Code wrote none (or wrote something else)."""
    return value[:_METADATA_MAX_LEN] if isinstance(value, str) else None


def _image_placeholder(source: Any) -> dict[str, Any]:
    """A pasted image as WHAT was there, never the bytes (since tap 0.9.17 the
    journal may add the SHA-256 of a researcher's paste and upload the bytes
    beside the batch: `pasted_images` below).

    The same shape codex_sanitize, pi_sanitize and kimi_sanitize already give
    a pasted image (`{type, mimeType, bytes}`, or a remote URL kept as a
    pointer). Claude Code was the one sanitizer still forwarding the base64.
    """
    if isinstance(source, dict):
        url = source.get("url")
        if (
            source.get("type") == "url"
            and isinstance(url, str)
            and url.startswith(("http://", "https://"))
            and len(url) <= _MAX_IMAGE_URL
        ):
            return {"type": "image", "source": {"type": "url", "url": url}}
        media = source.get("media_type")
        data = source.get("data")
    else:
        media = data = None
    return {
        "type": "image",
        "mimeType": media[:_METADATA_MAX_LEN] if isinstance(media, str) and media else "image",
        "bytes": len(data) if isinstance(data, str) else 0,
    }


class PastedImage(NamedTuple):
    """An image the researcher pasted into their own prompt, read from the RAW
    transcript line (each sanitizer's `pasted_images`).

    It never enters an event: `Journal.stage` decodes it, checks it, and puts
    only its SHA-256 on the placeholder the sanitizer made for it, matching
    the two by order and by `encoded`, the size that placeholder records as
    `bytes`. The bytes wait in the journal until they are uploaded.
    """

    #: The media type the transcript declares (checked against the bytes).
    media_type: str
    #: The base64 payload.
    data: str
    #: The placeholder's `bytes` for this image (its encoded size).
    encoded: int


def data_url_image(url: Any) -> PastedImage | None:
    """A `data:<type>;base64,<payload>` URL as a PastedImage, else None.

    The media type is read as the Codex and Kimi placeholders read it (the
    text before the first `;`), so the two agree."""
    if not isinstance(url, str) or not url.startswith("data:"):
        return None
    comma = url.find(",")
    if comma < 0:
        return None
    media, *params = url[5:comma].split(";")
    media = media.strip()
    if not media or "base64" not in (param.strip().lower() for param in params):
        return None
    return PastedImage(media, url[comma + 1 :], len(url))


def pasted_images(event: Any) -> list[PastedImage]:
    """The images the researcher pasted into a Claude Code prompt, in order.

    Claude Code writes a paste as a top-level `image` block with an inline
    base64 `source` in the user's own message. What a TOOL showed the agent
    (a `Read` of a PNG, a screenshot tool) sits inside a `tool_result` block
    and is never read here, and neither is a line Claude Code itself wrote
    in the user's place: an injected meta turn (`isMeta`), a tool-result line
    (`toolUseResult`), a compaction summary, or a sidechain (a subagent's
    prompt, written by the agent).
    """
    if not isinstance(event, dict) or event.get("type") != "user":
        return []
    if (
        event.get("isMeta") is True
        or event.get("isCompactSummary") is True
        or event.get("isSidechain") is True
        or "toolUseResult" in event
    ):
        return []
    message = event.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list) or message.get("role") != "user":
        return []
    found = []
    for block in content:
        if not isinstance(block, dict) or block.get("type") != "image":
            continue
        source = block.get("source")
        if not isinstance(source, dict) or source.get("type") != "base64":
            continue
        media, data = source.get("media_type"), source.get("data")
        if isinstance(media, str) and isinstance(data, str) and data:
            found.append(PastedImage(media, data, len(data)))
    return found
