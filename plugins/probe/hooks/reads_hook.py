#!/usr/bin/env python3
"""Hands the Probe daemon's `[Probe]` messages to the coding agent (daemon reads).

The daemon's reader writes messages to `<state>/probe/reads/messages/<sid>/`;
this hook delivers them. It reads the SAME files with the SAME rules as
`probe.daemon.mailbox` (it cannot import `probe`: stdlib only, Python 3.9), so
the few functions it needs are mirrored below and a parity test renders the
same files through both.

    UserPromptSubmit   start a new turn token (not for the Stop waiter's own
                       wake, which is the same turn going on); deliver every
                       waiting answer (answer / nothing found / failed) and
                       partial answer (`partial`: the reader's early part of
                       an answer, not while a `probe ask --wait` holds its ask), run
                       alert and message Probe held for the session (`origin`
                       "inbox": its person's, or one of their agent sessions'),
                       every message from the daemon's writer (its replies and
                       receipts), plus at most ONE unasked message of the
                       reader's and at most ONE hint (the Probe service's,
                       `origin` "hint") for the turn, as `additionalContext`.
                       Never a helper agent's prompt (Codex fires one for a
                       helper with the main `session_id`): see below
    PostToolUse        the same, after each MAIN-agent tool call. A helper
                       agent's tool call never claims: its context is not the
                       main agent's, and a message put there would vanish with it
    Stop               the wake, only in an interactive session: while an ask (or
                       a request to the writer, `probe ask --writer`) is open,
                       and while the session's daemon worker runs or the Probe service
                       polls for it (an inline chat). Waits in the
                       background (Claude Code's `asyncRewake`) up to WAKE_ASK_MAX_S
                       for an open ask's end, and up to ALERT_WAKE_MAX_S for a
                       run alert or an inbox message (never the Probe team's); claims what came, writes it to stderr and exits
                       2, which wakes the model with it. Claude Code runs one waiter per kind of
                       message (GROUP_ENV: run alert, answer, message), so its chat line names
                       the kind. A new prompt, a tool call
                       that took the answer first, the worker gone or the chat switched
                       off (nobody would read a claimed alert), or a newer
                       Stop's waiter (one waits per session and kind), and it exits 0
                       quietly. A writer's receipt or a partial answer never wakes it.
                       It sleeps on the Probe service's `mailbox.changed` watch
                       of this session's files (`ServiceWatch`; the service looks
                       once for the machine) and looks on its own at least every
                       SERVICE_RECHECK_S; with no service answering it polls the
                       files every WAKE_POLL_S / ALERT_POLL_S, as before.
                       A hold (POLICY_HOLD, the service's run for a harness whose
                       turn end waits on the hook: Cursor) waits only for the
                       agent's own asks, up to HOLD_MAX_S, never at the end of a
                       turn its own reply started, and writes a receipt for the
                       service to settle once that reply is built (harness-parity H8).

ONE UNASKED MESSAGE PER TURN. Every prompt writes a new token to `turns/<sid>`:
this hook when a message waits, and otherwise the bash fast path in its
`routes.json` route itself (for a session the reader serves), so a turn with nothing to deliver still
ends the last one and wakes no stale waiter. The turn's slot is an exclusive create
of `turns/<sid>.unasked-<token>`: of any number of hooks racing in one turn
(parallel tool calls), exactly one gets it. A hint has a slot of its own
(`turns/<sid>.hint-<token>`), so one hint and one reader message can both go out
in a turn. Answers, partial answers, run alerts and inbox messages are exempt.
Unasked messages, hints and partial answers never wake the agent.

ONE OWNER PER MESSAGE. Delivery is `os.rename` into `claimed/<sid>/`: exactly one
deliverer wins; `claimed/<sid>/log.jsonl` says who. The Probe service owns
delivery (plan Q2): this hook runs only under the service, and claims through it
(`claim_all`, `mailbox.claim`: the rename, done there; the service lets its own
route children claim, #3361). A message the service did not take (no answer, busy,
a refusal) waits for the next hook; nothing is claimed here. A claim the service
made whose answer never came (it stalled, or died) is found by the request's
token in the claim log once the request's deadline has passed, which the
service never acts past: nothing is lost or delivered twice either way.

Wired in `routes.json` (prompt, after-tool-call; run by `dispatch.py` behind the
frozen hooks.json entries, with the after-tool-call fast path copied into
`dispatch.py`'s `reads_waiting`) behind a bash fast path that exits before starting
Python unless a message waits for THIS session, a service claim made for one
of its deliverers was never received (`claimed/<sid>/*.*.json`: `deliver_orphans`) or the service
asks what this chat hands over (`labels/<sid>.ask`: `answer_labels_ask`), and in
`claude-reads.json` (the Stop waiter; Claude Code only, since `asyncRewake` is a
Claude Code key). Under Codex: the same prompt and after-tool-call delivery; its
wake is the Probe service's queued line (`probe.service.mail.waker`), never this Stop.

SERVER MESSAGES (kind "server": the Probe server's own refusal, posted by the tap or the
service). Their own lane on prompt, tool use AND Stop (a waiting one wakes the agent), never a
turn's slot; the agent reads the server's sentence quoted under `[Probe] Notice from Probe
(server):`. The PERSON gets one `systemMessage` banner per message for a warning or blocking
one (`take_banners`: an exclusive marker beside the claim, so both plugins' hooks show it once);
a Stop wake counts as shown, since the woken turn is in front of them. A NOTICE (wave 2: severity
warning, posted by a `probe` command the agent ran) is the person's once per COMPUTER: its banner
also takes the person's claim in the seen ledger every client shares (`_server_ledger.py`).
A message from the PROBE TEAM has its banner too (`take_team_banners`), by such a marker for each version of
its words: only in the output that shows the agent that message, and given back with it.

SHOWN, SAID AT ONCE (G7). Once its output carrying a message Probe held for the
session (`origin` "inbox") went out -- and only then, after its `shown` line --
the hook tells Probe itself (`report_delivered`: `delivered_to_agent`, under
the lease holder's name the worker wrote in the file, with the daemon's own key
from the CLI config), best effort and within REPORT_BUDGET_S in all, never
following a redirect (the key goes to the configured API only): a daemon that
dies before its own report never leaves the message for another machine to show
again. No key, no holder named (an older worker's file), or no answer in time:
nothing more. An inbox message whose output never went out goes back to waiting
(`_message_handover.settle`), so the next hook shows it; Probe is never told it was shown.

Fail-soft: any error prints nothing and exits 0; a hook never breaks a session.
"""

from __future__ import annotations

import functools
import json
import os
import re
import secrets
import sys
import time
from pathlib import Path

# Mirrors of `probe.daemon.mailbox` (the parity test pins them).
HOLD_FRESH_S = 15.0
#: `mailbox.ALIVE_EVERY_S`: this hook's heartbeat for the session, at most this often.
ALIVE_EVERY_S = 30.0
ANSWER_TTL_S = 24 * 3600
KIND_MESSAGE = "message"
KIND_ANSWER = "answer"
KIND_NOTHING = "nothing"
KIND_FAILED = "failed"
KIND_ALERT = "alert"
TEXT_MESSAGE = "[Probe] relevant info from daemon:\n{message}"
TEXT_ANSWER = '[Probe] Answer to your ask {id}:\n{message}'
TEXT_NOTHING = ("[Probe] Answer to your ask {id}: nothing found in the team's searchable records (this chat's own "
                "runs and projects are left out; its writes are in its logbook).")
TEXT_FAILED = '[Probe] Your ask {id} failed: {reason}. No answer is coming for it.'
#: A partial answer (`partial` on a MESSAGE with `ask`) and the endings after one (S1).
TEXT_PARTIAL = ('[Probe] Partial answer to your ask {id} - the daemon is still looking; the full '
                "answer follows:\n{message}")
NOTHING_MORE = "(the daemon found nothing more)"
#: A line of a message's sources list, and the longest one (`probe.shared.mailbox.citations`, mirrored):
#: NOTHING_MORE goes above the list, which stays last.
SOURCE_LINE = re.compile(r"^(?:\*\*)?\[(\d{1,2})\](?:\*\*)? *[-–—] *(\S.{0,119}?) *\(id:([^\s()]{1,100})\)[.,;]?$")
SOURCE_LINE_CHARS = 250
TEXT_NOTHING_AFTER_PARTIAL = ('[Probe] Answer to your ask {id}: nothing more in the team\'s '
                              "records beyond the partial answer.")
TEXT_FAILED_AFTER_PARTIAL = ('[Probe] Your ask {id} stopped: {reason}. No fuller answer is '
                             "coming; the partial answer is what there is.")
TEXT_ALERT = "[Probe] Run alert\n{message}"
ORIGIN_WRITER = "writer"
#: A hint the Probe service posted: its own slot, its text shown as it came.
ORIGIN_HINT = "hint"
HINT_PREFIX = "[Probe] "
#: A message Probe held for this session (G7): delivered like a run alert, its
#: text (the worker's whole delivered line) shown as it came.
ORIGIN_INBOX = "inbox"
#: A message of the Probe team's: delivered as those, but it wakes nobody. Its `allow_all_text` is shown in place of
#: `text` to an agent that asks its person nothing (`_get_shown_text`).
ORIGIN_PROBE_TEAM = "probe_team"
INBOX_ORIGINS = (ORIGIN_INBOX, ORIGIN_PROBE_TEAM)
INBOX_PREFIX = "[Probe] Message from "
#: `mailbox.inbox_safe`, the delivery rule (the parity test pins it): only the
#: label's own `[Probe]` opens the message; the tag elsewhere reads `(Probe`,
#: and every further line is quoted, so no body line can start a message.
INBOX_QUOTE = "> "
INBOX_LABEL_TAG = "[Probe]"
#: `mailbox.TEXT_INBOX_PROBE_TEAM`: a Probe team message's first line.
TEXT_INBOX_PROBE_TEAM = "[Probe] Message from the Probe team:"
#: `mailbox.TEXT_PROBE_TEAM_BANNER_PLAIN`: its person's line where the service wrote none (`person_line`), one from before it.
TEXT_PROBE_TEAM_BANNER_PLAIN = "[Probe] The Probe team sent your agent a message."
INBOX_TAG = re.compile(r"\[probe", re.IGNORECASE)
INBOX_TAG_SAFE = "(Probe"
INBOX_LINE_BREAK = re.compile("\r\n|[\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029]")
SLOT_UNASKED = "unasked"
SLOT_HINT = "hint"
TEXT_WRITER_REPLY = "[Probe] The writer's reply:\n{message}"
TEXT_WRITER_RECEIPT = "[Probe] The writer recorded: {message}"
TEXT_WRITER_FAILED = "[Probe] The writer did not run your request: {reason}"
#: `mailbox.WRITER_RELAY_PREFIX` / `TEXT_WRITER_RELAY`: a writer receipt for the
#: researcher (a headline metric or a best pick the writer set), under its own label.
WRITER_RELAY_PREFIX = "Tell the researcher: "
TEXT_WRITER_RELAY = "[Probe] {message}"
#: `mailbox.Kind.SERVER` and its texts (the parity test pins them): a message from the Probe
#: server (a refusal). Its own lane on prompt, tool use and Stop; the agent reads the server's
#: sentence quoted under its own label, and the PERSON gets one banner per message for these
#: severities and audiences (this hook is its one emitter: `dispatch.py` joins every banner).
KIND_SERVER = "server"
SERVER_ID_PREFIX = "n"
SERVER_FILE_HEAD = "0" * 20
SERVER_PREFIX = "[Probe] Notice from Probe (server): "
TEXT_SERVER = SERVER_PREFIX + '"{message}"'
TEXT_SERVER_BANNER = "Probe: {message}"
BANNER_SEVERITIES = ("warning", "blocking")
AGENT_AUDIENCES = ("agent", "both")
PERSON_AUDIENCES = ("person", "both")
#: `claimed/<sid>/<message id>.banner`: its person's banner was shown (an exclusive create). By
#: id, so a file an older service named by time gets its one banner too. A Probe team message's is
#: `<message id>.<digest>.banner`: changed words have their own line, and no marker is ever taken over.
BANNER_SUFFIX = ".banner"
BANNER_ID_RE = re.compile(r"[A-Za-z0-9_]{1,64}")

#: What the RESEARCHER sees when something fails: a `systemMessage` (shown in
#: the UI, never in the model's context), once per change of state. Mirrors
#: `mailbox.FAILURE_MESSAGES` (the parity test pins them).
STATUS_OK = "ok"
STATUS_TURN_STOPPED = "reader_turn_stopped"
DAEMON_STOPPED = "daemon_stopped"
FAILURE_MESSAGES = {
    # The one owner's text (`_session_marker.DAEMON_STOPPED_TEXT`, daemon-files-runs D24); filled by
    # `_session_marker.make_daemon_down_line` with the fix and the chat's waiting runs.
    DAEMON_STOPPED: "The Probe daemon is {reason}, so it can't file this chat's runs ({waiting}). Fix: {fix}. Or switch this chat to inline now: type `/probe inline` and your agent records and files them; `/probe on` hands back once the Probe daemon is fixed.",
    "reader_failing": "Probe daemon's reader failing: {reason}.",
    STATUS_TURN_STOPPED: "Probe daemon's reader stopped a turn: {why}.",
    "reads_unavailable": "Probe reads unavailable: {reason}.",
    STATUS_OK: "Probe daemon is running again.",
}
#: After these, "running again" is worth saying (a stopped turn is an event).
OUTAGES = (DAEMON_STOPPED, "reader_failing", "reads_unavailable")

#: One unasked message per researcher turn, and one more per this long of a long
#: turn (mirrors `mailbox.UNASKED_WINDOW_S`).
UNASKED_WINDOW_S = 10 * 60

#: The Stop waiter looks this often...
WAKE_POLL_S = 0.5
#: ...for at most this long for an open ask's end: as long as the reader may take,
#: its ask timeout (`daemon/lanes/reader.py` READ_ASK_TIMEOUT_S), past which the ask
#: is closed as failed.
WAKE_ASK_MAX_S = 600.0
#: A hold (POLICY_HOLD: Cursor, whose turn end waits on the hook) waits at most this
#: long: its stop hook's budget is 160 s (`cursor_agent/hook_routes.py` WAIT_TIMEOUTS).
HOLD_MAX_S = 150.0
#: A request to the writer (`probe ask --writer`, ids "w...") is answered or failed
#: by the end of its run, at most twice the writer's 45-minute timeout
#: (`requests.py`): the waiter waits for it this long, at ALERT_POLL_S past WAKE_ASK_MAX_S.
REQUEST_WAKE_MAX_S = 95 * 60.0
REQUEST_ID_PREFIX = "w"
#: With no ask left to wait for, it looks for run alerts this often...
ALERT_POLL_S = 2.0
#: ...for at most this long (its hook timeout, in `claude-reads.json`, is a minute
#: longer). An idle session stays open for days; a fixed half-day ceiling would
#: end the wake while the session is still there, and no Stop comes to re-arm it.
ALERT_WAKE_MAX_S = 7 * 86400.0
#: The worker's lock must be free this long before the waiter stops expecting
#: alerts: a worker restarts (a CLI reinstall respawns it within ~6 s, a crash
#: within 30 s), and one look at a free lock would end the wake for good -- no
#: Stop comes to re-arm it while the agent is idle.
WORKER_GONE_GRACE_S = 90.0
#: The turn token used before any prompt hook has run in this session (a plugin
#: installed mid-session, a resumed one): the unasked slot still counts once.
NO_TURN = "start"
#: A prompt this soon after the Stop waiter woke the agent is that wake (Claude
#: Code runs the woken turn through the prompt hook), not the researcher's: the
#: turn goes on, so it gets no second unasked message.
WOKE_PROMPT_S = 120.0

#: With the Probe service watching this session's mailbox (`mailbox.changed`,
#: its `mailwatch.py`), the waiter sleeps on the service's socket instead of
#: looking every WAKE_POLL_S / ALERT_POLL_S, and still looks on its own at least
#: this often: the worker's lock, and any event the service did not send.
SERVICE_RECHECK_S = 30.0
#: With no service answering (none runs, one from before the topic, it went
#: away), the waiter polls as above and asks the service again this often...
SERVICE_RETRY_S = 30.0
#: ...and this soon after one it had went away (an update restarts it).
SERVICE_LOST_RETRY_S = 3.0
#: Connect, hello and subscribe, at most (the subscribe's answer waits for the
#: service's baseline of this session's files).
SERVICE_TIMEOUT_S = 4.0
#: `off`: never ask the service (a test, a fault being chased); `_service_rpc`
#: also reads PROBE_HOOK_SERVICE.
SERVICE_ENV = "PROBE_READS_SERVICE"
#: The Probe service runs a frozen hook shim's Stop wake (codex-capture-fixes D38)
#: as slices of at most a minute, the shim calling again while each says "not
#: yet": the wait's id (the shim's own for the hook, the same on every slice) and
#: this slice's length. One wait's turn, waiter and start carry over between
#: slices in `turns/<sid>.wait-<id>.json`, so its ceilings count from the Stop.
WAIT_ID_ENV = "PROBE_READS_WAIT_ID"
SLICE_ENV = "PROBE_READS_SLICE_S"
#: A slice's exit when it ended with nothing to say and something still to wait for.
SLICE_OVER = 75
#: The Claude Code process a slice waits for (the service's pipes never hang up when it exits).
OWNER_ENV = "PROBE_READS_OWNER_PID"
#: What a Stop wait waits for, from the service's route (`WaitRoutes.policy`): POLICY_WAKE, the
#: harness backgrounds the hook and exit 2 wakes the model later (Claude Code's `asyncRewake`);
#: POLICY_HOLD, the turn's end waits on the hook and its reply starts the next turn (Cursor).
POLICY_ENV = "PROBE_READS_POLICY"
POLICY_WAKE = "wake"
POLICY_HOLD = "hold"
#: Set by the Probe service on the routes it runs (`_hook_switches.VIA_ENV`).
VIA_ENV = "PROBE_HOOK_VIA"
#: The kind of message this Stop waiter wakes for: Claude Code runs one waiter per kind
#: (`claude-reads.json` through `stop-wake.sh`), each with its own chat label (`rewakeSummary`).
#: Unset (Cursor's hold, a claude-reads.json from before the split): every kind, in one waiter.
GROUP_ENV = "PROBE_READS_GROUP"
GROUP_ALERT = "alert"  # run alerts: "Probe run alert"
GROUP_ANSWER = "answer"  # the end of the agent's own ask or writer request: "Probe answer"
GROUP_MESSAGE = "message"  # inbox and server messages for the agent: "Probe message"
GROUPS = (GROUP_ALERT, GROUP_ANSWER, GROUP_MESSAGE)
#: The switch of a chat that reads or records with no daemon: `_session_marker.STATE_FULL`, `STATE_READ_ONLY`
#: (stop-wake.sh reads the same two).
INLINE_STATES = ("full", "read-only")
#: `probe.service.protocol.Topic.MAILBOX_CHANGED`.
TOPIC_MAILBOX_CHANGED = "mailbox.changed"
#: A claim through the service (`mailbox.claim`) carries a deadline this far
#: off, which the service never acts past; with no answer by then and
#: CLAIM_GRACE_S more, this hook takes what was claimed for it (the files its
#: token names); the rest waits for the next hook.
CLAIM_WAIT_S = 0.8
CLAIM_GRACE_S = 0.4
#: A service claim (`claimed/<stem>.<token>.json`) still not received this long
#: past its token's deadline is an orphan: its caller gave up (or the service's
#: rename landed after it looked), and the next deliverer delivers it.
ORPHAN_AFTER_S = CLAIM_GRACE_S + 1.0
#: A token that names no deadline (none this hook made): an orphan once it is
#: this old (the longest deadline the service takes, and the grace).
ORPHAN_UNDATED_S = 10.0 + CLAIM_GRACE_S + 1.0


# ---------------------------------------------------------------------------
# The mailbox, mirrored.
# ---------------------------------------------------------------------------



def _hook_harness():
    """The harness resolver beside this file, loaded by explicit path."""
    import importlib.util  # noqa: PLC0415

    key = "_probe_hooks._hook_harness"
    if key in sys.modules:
        return sys.modules[key]
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_hook_harness.py")
    spec = importlib.util.spec_from_file_location(key, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    spec.loader.exec_module(module)
    return module

def _root() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "probe" / "reads"


def _safe(session_id: str) -> str:
    return "".join(c for c in session_id if c.isalnum() or c in "-_") or "session"


def _messages_dir(sid: str) -> Path:
    return _root() / "messages" / _safe(sid)


def _claimed_dir(sid: str) -> Path:
    return _root() / "claimed" / _safe(sid)


def _asks_dir(sid: str) -> Path:
    return _root() / "asks" / _safe(sid)


def _requests_dir(sid: str) -> Path:
    return _root() / "requests" / _safe(sid)


def _turn_path(sid: str) -> Path:
    return _root() / "turns" / _safe(sid)


def _served(sid: str) -> bool:
    """A session the daemon's reader serves: its worker wrote a status file when
    the reader (and the run-alert poller beside it) started."""
    return (_root() / "status" / f"{_safe(sid)}.json").is_file()


def _is_polled_by_service(sid: str) -> bool:
    """Does the chat read or record with no daemon (inline)? The Probe service polls for its inbox messages
    (`probe.service.session_inbox`): no worker runs and no status file is written."""
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    try:
        state = (Path(base) / "probe" / "sessions" / f"{_safe(sid)}.state").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return False
    return state.strip() in INLINE_STATES


def _can_be_messaged(sid: str, group: "str | None") -> bool:
    """Is someone there to bring what `group`'s waiter waits for: a running worker, or for messages the service?"""
    return worker_alive(sid) or (group != GROUP_ALERT and _is_polled_by_service(sid))


def worker_alive(sid: str) -> bool:
    """`mailbox.worker_alive`: does a daemon worker hold this session's lock
    (`<state>/probe/daemon/<sid>.lock`, the store's own name) right now? A free
    lock is taken for an instant and let go: nobody holds it."""
    import fcntl  # noqa: PLC0415 -- POSIX only; a hook elsewhere fails soft

    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    path = Path(base) / "probe" / "daemon" / f"{_safe(sid)}.lock"
    if not path.exists():
        return False
    try:
        with path.open("a") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return True
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            return False
    except OSError:
        return False


def _read_json(path: Path) -> "dict | None":
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _optional_str(value: object) -> bool:
    return value is None or isinstance(value, str)


def _message(data: "dict | None") -> "dict | None":
    """`Message.from_dict`, plus: a file this hook could not render is not a
    message (so it is never claimed and lost)."""
    if not data:
        return None
    try:
        msg = {
            "id": str(data["id"]), "session": str(data["session"]), "kind": str(data["kind"]),
            "text": str(data.get("text") or ""), "ask": data.get("ask"), "question": data.get("question"),
            "reason": data.get("reason"), "made_at": float(data.get("made_at") or 0.0),
            "expires_at": float(data.get("expires_at") or 0.0), "origin": data.get("origin"),
            "severity": data.get("severity"), "audience": data.get("audience"),
            "partial": data.get("partial") is True, "allow_all_text": data.get("allow_all_text"),
            "person_line": data.get("person_line"),
        }
    except (KeyError, TypeError, ValueError):
        return None
    if not all(_optional_str(msg[k]) for k in ("ask", "question", "reason", "origin", "severity", "audience",
                                                "allow_all_text", "person_line")):
        return None
    return msg


def _is_partial(msg: dict) -> bool:
    """`Message.is_partial`: the reader's partial answer to an ask (S1). Delivered like
    the ask's end (outside the turn's slot, never while a `--wait` holds the ask), and
    it never wakes: its ask's end does."""
    return bool(msg.get("partial")) and msg.get("kind") == KIND_MESSAGE and bool(msg.get("ask"))


def _is_for_agent(msg: dict) -> bool:
    """Whether the agent is shown `msg`: all but a server message for the person alone."""
    return msg.get("kind") != KIND_SERVER or (msg.get("audience") or "both") in AGENT_AUDIENCES


#: `mailbox.UNSEEN`: Unicode's Default_Ignorable_Code_Point.
UNSEEN = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f\u3164"
                    "\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufff8\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]")
#: `mailbox.INBOX_TAG_FOLDED`, `_tag_spans`, `_untagged` (the parity test pins them).
#: The tag as the matcher reads it: after NFKC folding (a fullwidth `［Ｐｒｏｂｅ］`
#: is the tag), without format characters (Unicode Cf: a zero-width space in
#: `[Pro\u200bbe]` hides nothing) and UNSEEN ones, in lower case (review of #3451).
INBOX_TAG_FOLDED = "[probe"


def _tag_spans(value: str) -> "list[tuple[int, int]]":
    """Where `value` carries the tag, as (start, end) of the original text: the
    ASCII spelling in any case, or any lookalike that NFKC folds to it, with
    format or UNSEEN characters inside or around it."""
    if value.isascii():
        return [(m.start(), m.end()) for m in INBOX_TAG.finditer(value)]
    import unicodedata

    folded: list = []  # (character, where its original character starts)
    for at, ch in enumerate(value):
        if unicodedata.category(ch) == "Cf" or UNSEEN.match(ch):
            continue
        for piece in unicodedata.normalize("NFKC", ch).lower():
            folded.append((piece, at))
    text = "".join(piece for piece, _ in folded)
    spans = []
    found = text.find(INBOX_TAG_FOLDED)
    while found != -1:
        last = found + len(INBOX_TAG_FOLDED) - 1
        spans.append((folded[found][1], folded[last][1] + 1))
        found = text.find(INBOX_TAG_FOLDED, last + 1)
    return spans


def _untagged(value: str) -> str:
    """`value` with every tag (`_tag_spans`) read `(Probe`."""
    out, done = [], 0
    for start, end in _tag_spans(value):
        if start < done:
            continue
        out.append(value[done:start])
        out.append(INBOX_TAG_SAFE)
        done = end
    out.append(value[done:])
    return "".join(out)


def one_label(text: str) -> str:
    """`mailbox.one_label`: only a delivered message's own label keeps `[Probe]`."""
    if not text.startswith(INBOX_LABEL_TAG):
        return _untagged(text)
    return INBOX_LABEL_TAG + _untagged(text[len(INBOX_LABEL_TAG):])


def quote_lines(text: str) -> str:
    """`mailbox.quote_lines`: every line after the first quoted, and no word changed."""
    first, *rest = INBOX_LINE_BREAK.split(text)
    return "\n".join([first] + [line if line.startswith(INBOX_QUOTE) else INBOX_QUOTE + line for line in rest])


def inbox_safe(text: str) -> str:
    """`mailbox.inbox_safe`: an inbox message's text under the delivery rule."""
    first, *rest = INBOX_LINE_BREAK.split(text)
    head = first[:len(INBOX_LABEL_TAG)] + _untagged(first[len(INBOX_LABEL_TAG):])
    lines = [_untagged(line) for line in rest]
    return "\n".join([head] + [line if line.startswith(INBOX_QUOTE) else INBOX_QUOTE + line for line in lines])


def render_server_text(text: str) -> str:
    """`mailbox.render_server_text`: the server's sentence, quoted under its own label."""
    first, *rest = INBOX_LINE_BREAK.split(text)
    head = TEXT_SERVER.format(message=_untagged(" ".join(first.split())).replace('"', "'"))
    return "\n".join([head] + [INBOX_QUOTE + _untagged(line) for line in rest if line.strip()])


def render_server_banner(text: str) -> str:
    """`mailbox.render_server_banner`: the person's one-line banner."""
    return TEXT_SERVER_BANNER.format(message=" ".join(text.split()))


def add_to_body(text: str, line: str) -> str:
    """`citations.add_to_body`: `line` after the text's body, above its sources list (the run of source lines
    at the bottom)."""
    lines = (text or "").rstrip().split("\n")
    first_source = len(lines)
    for index in range(len(lines) - 1, -1, -1):
        stripped = lines[index].strip()
        if not stripped:
            continue
        if len(stripped) > SOURCE_LINE_CHARS or not SOURCE_LINE.match(stripped):
            break
        first_source = index
    body = "\n".join(lines[:first_source]).strip()
    sources = [lines[i].strip() for i in range(first_source, len(lines)) if lines[i].strip()]
    body = f"{body}\n{line}" if body else line
    return "\n\n".join([body, "\n".join(sources)]) if sources else body


def rendered(msg: dict) -> str:
    """`Message.rendered`: what the main agent reads, under the one-label rule; the Probe team's as written."""
    text = msg.get("text") or ""
    if msg.get("origin") == ORIGIN_PROBE_TEAM and msg.get("kind") == KIND_MESSAGE and (
            INBOX_LINE_BREAK.split(text, maxsplit=1)[0] == TEXT_INBOX_PROBE_TEAM):
        return quote_lines(text)
    return one_label(_framed(msg))


def _framed(msg: dict) -> str:
    kind = msg.get("kind")
    text = msg.get("text") or ""
    if kind == KIND_SERVER:
        return render_server_text(text)
    if msg.get("origin") == ORIGIN_HINT and kind == KIND_MESSAGE and text.startswith(HINT_PREFIX):
        return text  # rendered whole by Probe, its framing included; else framed as its kind
    if msg.get("origin") in INBOX_ORIGINS and kind == KIND_MESSAGE and text.startswith(INBOX_PREFIX):
        return inbox_safe(text)  # the delivered line, labelled by the worker, under the rule
    if msg.get("origin") == ORIGIN_WRITER:
        if kind == KIND_FAILED:
            return TEXT_WRITER_FAILED.format(reason=msg.get("reason") or "unknown")
        if kind == KIND_MESSAGE and text.startswith(WRITER_RELAY_PREFIX):
            return TEXT_WRITER_RELAY.format(message=text)
        if kind == KIND_MESSAGE:
            return TEXT_WRITER_RECEIPT.format(message=msg.get("text") or "")
        return TEXT_WRITER_REPLY.format(message=msg.get("text") or "")
    after = bool(msg.get("partial"))  # an ask's end after a partial answer
    if _is_partial(msg):
        return TEXT_PARTIAL.format(id=msg.get("ask"), message=text)
    if kind == KIND_ANSWER:
        answer = add_to_body(text, NOTHING_MORE) if after else text
        return TEXT_ANSWER.format(id=msg.get("ask"), message=answer)
    if kind == KIND_NOTHING:
        return (TEXT_NOTHING_AFTER_PARTIAL if after else TEXT_NOTHING).format(id=msg.get("ask"))
    if kind == KIND_FAILED:
        return (TEXT_FAILED_AFTER_PARTIAL if after else TEXT_FAILED).format(
            id=msg.get("ask"), reason=msg.get("reason") or "unknown")
    if kind == KIND_ALERT:
        return TEXT_ALERT.format(message=msg.get("text") or "")
    return TEXT_MESSAGE.format(message=msg.get("text") or "")


def waiting(sid: str, now: "float | None" = None) -> "list[tuple[Path, dict]]":
    """Messages waiting for delivery, oldest first; expired and malformed ones skipped."""
    now = time.time() if now is None else now
    folder = _messages_dir(sid)
    out = []
    if not folder.is_dir():
        return out
    for path in sorted(folder.glob("*.json")):
        msg = _message(_read_json(path))
        if msg is None or (msg["expires_at"] and msg["expires_at"] < now):
            continue
        out.append((path, msg))
    return out


def held(sid: str, ask_id: object, now: "float | None" = None) -> bool:
    """Is a `probe ask --wait` still waiting for this ask's answer?"""
    if not ask_id or not isinstance(ask_id, str):
        return False
    try:
        age = (time.time() if now is None else now) - (_asks_dir(sid) / f"{ask_id}.alive").stat().st_mtime
    except OSError:
        return False
    return age < HOLD_FRESH_S


def touch_alive(sid: str, by: str, now: "float | None" = None) -> None:
    """`mailbox.touch_alive`: a deliverer ran for the session (the Probe
    service's hint lane reads it). At most every ALIVE_EVERY_S; never raises."""
    now = time.time() if now is None else now
    path = _root() / "alive" / f"{_safe(sid)}.json"
    try:
        if now - path.stat().st_mtime < ALIVE_EVERY_S:
            return
    except OSError:
        pass
    try:
        _write_atomic(path, json.dumps({"at": now, "by": by}, sort_keys=True))
    except OSError:
        pass


def _labels_path(sid: str) -> Path:
    return _root() / "labels" / f"{_safe(sid)}.json"


#: In pi's prompt (`pi/hook_routes.to_lane_payload`): a person is with the very process that asks.
ATTENDED_KEY = "probe_is_attended"


def can_take_team_messages(sid: str, payload: dict) -> bool:
    """May the process this hook runs for have the Probe team's messages now? Not one no person is with
    (`is_unattended`; another process of the session may have one): "tell your researcher" would reach nobody, and it
    would count as read. Said on disk too, only for the service (`mailbox.can_hand_over`): it asks Probe for them only
    then. pi's extension says that itself: it updates apart."""
    hooks = _hook_harness()
    harness = hooks.current()
    if harness.id == "pi":  # harness-literal-ok: the one harness with a second deliverer, its extension
        return payload.get(ATTENDED_KEY) is True
    marker, row = hooks.load_sibling("_session_marker"), hooks.registry().get(harness.id)
    is_open = not marker.is_unattended(row)
    said = {"at": time.time(), "origins": [ORIGIN_PROBE_TEAM] if is_open else [], "by": marker.find_chat_process(row)}
    try:
        _write_atomic(_labels_path(sid), json.dumps(said, sort_keys=True))
    except OSError:
        pass  # the service asks for none: they wait
    return is_open


def answer_labels_ask(sid: str, payload: dict) -> bool:
    """The Probe service asked what this chat hands over (`mailbox.ask_for_labels`): say it. A helper agent's hook may:
    it runs in the same process. Taken first, so a disk that keeps no answer costs one Python per check-in at most.
    Was it all this hook was started for? Then it leaves nothing else: a turn or a state line written here would start
    Python at later prompts of a chat Probe has nothing for."""
    try:
        _labels_path(sid).with_suffix(".ask").unlink()
    except OSError:
        return False
    can_take_team_messages(sid, payload)
    name, reads = _safe(sid), _root()
    return daemon_down(sid) is None and not any(path.exists() for path in (
        *(reads / kind / name for kind in ("messages", "claimed", "turns", "asks", "requests")),
        reads / "status" / f"{name}.json", reads.parent / "sessions" / f"{name}.waiting"))


def _has_fresh_labels(sid: str) -> bool:
    try:
        return time.time() - _labels_path(sid).stat().st_mtime < ALIVE_EVERY_S
    except OSError:
        return False


def _log_claim(sid: str, message_id: str, by: str, msg: "dict | None", receipt: "str | None" = None) -> bool:
    """`mailbox._log_claim`: one claim log line, with the message's `origin`
    when it has one (a hint, the writer's), and `shows: 1`: this hook writes a
    `shown` line once it handed the message over (`mark_shown`), so a claim
    with none is a hint lost between the two (`service.hints.delivery_receipt`),
    and an inbox message with none is not shown (`mailbox.InboxClaims`).
    `receipt`: the token of a Probe service claim this hook received (the
    service's own line carries no marker). Is the line written?"""
    entry = {"id": message_id, "by": by, "at": time.time(), "shows": 1,
             **({"digest": _handover("handover").make_digest(msg.get("text"), msg.get("allow_all_text"))} if msg else {})}
    if receipt:
        entry["receipt"] = receipt
    origin = msg.get("origin") if msg else None
    if isinstance(origin, str) and origin:
        entry["origin"] = origin
    try:
        with (_claimed_dir(sid) / "log.jsonl").open("a", encoding="utf-8") as log:
            log.write(json.dumps(entry) + "\n")
    except OSError:
        return False
    return True


def open_asks(sid: str, now: "float | None" = None) -> "list[str]":
    """Ask and request ids still waiting for their end: filed or taken, younger
    than ANSWER_TTL_S, with no ending message claimed yet."""
    now = time.time() if now is None else now
    asked = {}
    for folder, pattern, field in ((_asks_dir(sid), "a*.json", "question"),
                                   (_asks_dir(sid) / ".taken", "a*.json", "question"),
                                   (_requests_dir(sid), "w*.json", "text"),
                                   (_requests_dir(sid) / ".taken", "w*.json", "text")):
        if not folder.is_dir():
            continue
        for path in folder.glob(pattern):
            data = _read_json(path)
            try:
                ask_id, asked_at = str(data["id"]), float(data["asked_at"])  # type: ignore[index]
                str(data["session"]), str(data[field])  # type: ignore[index]
            except (KeyError, TypeError, ValueError):
                continue
            if now - asked_at < ANSWER_TTL_S:
                asked[ask_id] = asked_at
    folder = _claimed_dir(sid)
    if folder.is_dir():
        for path in folder.glob("*.json"):
            if path.name.count(".") > 1:
                continue  # a service claim not received yet: its ask is still open
            data = _read_json(path)
            if data and data.get("ask") and data.get("kind") != KIND_MESSAGE:
                asked.pop(str(data["ask"]), None)
    return sorted(asked, key=lambda i: (asked[i], i))


# ---------------------------------------------------------------------------
# What the researcher is told when something fails.
# ---------------------------------------------------------------------------


def daemon_down(sid: str, now: "float | None" = None) -> "str | None":
    """Why this session's Probe daemon is down (a `DAEMON_REASON_WORDS` key), or None: the one owner's
    answer (`_session_marker.get_daemon_outage`, daemon-files-runs D24), so a missing lease in its start's
    grace, a hand-over and a live lease read as healthy here as everywhere."""
    try:
        return _hook_harness().load_sibling("_session_marker").get_daemon_outage(sid, now=now)
    except Exception:  # noqa: BLE001 -- unreadable: no outage said, as before a lease
        return None


def _daemon_down_line(sid: str, reason: str) -> "tuple[str, str]":
    """The researcher's line for a down Probe daemon, naming this chat's waiting runs, and its state key
    (a new waiting run is news; the same outage and count are not)."""
    marker = _hook_harness().load_sibling("_session_marker")
    names = marker.get_waiting_names(sid)
    return marker.make_daemon_down_line(reason, names, session_id=sid), f"{DAEMON_STOPPED}|{reason}|{len(names)}"


def _status_paths(sid: str) -> "tuple[Path, Path]":
    folder = _root() / "status"
    return folder / f"{_safe(sid)}.json", folder / f"{_safe(sid)}.shown"


def researcher_notice(sid: str, now: "float | None" = None) -> "str | None":
    """The one line to show the researcher now, or None: the daemon's or the
    reader's state, when it differs from the last one shown (recorded as shown here)."""
    change = notice_change(sid, now)
    if change is None:
        return None
    text, key = change
    return text if _record_notice(sid, key) else None


def notice_change(sid: str, now: "float | None" = None) -> "tuple[str | None, str] | None":
    """`(line or None, its state key)` when the daemon's or the reader's state differs from the last one
    shown (a change with nothing to say has no line), else None. Records nothing but the first baseline."""
    status_file, shown_file = _status_paths(sid)
    down = daemon_down(sid, now)
    down_line = None
    if down is not None:
        down_line, key = _daemon_down_line(sid, down)
        state, reason = DAEMON_STOPPED, down
    else:
        status = _read_json(status_file) or {}
        state = status.get("state") if isinstance(status.get("state"), str) else STATUS_OK
        reason = status.get("reason") if isinstance(status.get("reason"), str) else ""
        key = f"{state}|{reason}"
        if state == STATUS_TURN_STOPPED:
            key += f"|{status.get('since')}"  # each stopped turn is its own event
    try:
        last, seen = shown_file.read_text(encoding="utf-8"), True
    except OSError:
        last, seen = f"{STATUS_OK}|", False
    if key == last:
        # The baseline, written once, and a rewritten status or waiting list with nothing new to say (a run waiting
        # while the Probe daemon runs): recorded again, so the fast path's `-nt` goes quiet instead of waking every
        # tool call.
        if not seen or _is_state_newer(sid):
            _record_notice(sid, key)
        return None
    if state == STATUS_OK:
        return (FAILURE_MESSAGES[STATUS_OK] if last.split("|", 1)[0] in OUTAGES else None), key
    if down_line is not None:
        return down_line, key
    text = FAILURE_MESSAGES.get(state)
    return (text.format(reason=reason or "unknown", why=reason or "unknown") if text else None), key


def _is_state_newer(sid: str) -> bool:
    """Is this chat's status file or its waiting list (`<sessions>/<sid>.waiting`), the two paths routes.json's
    fast path and `dispatch.reads_waiting` stat, newer than the last state shown? Unreadable: no."""
    status_file, shown_file = _status_paths(sid)
    try:
        shown_at = shown_file.stat().st_mtime
    except OSError:
        return False
    for path in (status_file, _root().parent / "sessions" / f"{_safe(sid)}.waiting"):
        try:
            if path.stat().st_mtime > shown_at:
                return True
        except OSError:
            pass
    return False


def _record_notice(sid: str, key: str) -> bool:
    """The state `key` recorded as shown (the fast path's `-nt` then goes quiet). False: not written."""
    try:
        _write_atomic(_status_paths(sid)[1], key)
    except OSError:
        return False
    return True


def shows_person_line() -> bool:
    """Does the harness running this hook show the person its `systemMessage`
    (`_hook_harness.Row.shows_person_line`: not Kimi Code, not Cursor)? Unknown reads as yes."""
    try:
        return _hook_harness().current().shows_person_line()
    except Exception:  # noqa: BLE001 -- no registry here: as before this rule
        return True


def researcher_lines(sid: str) -> "tuple[str | None, tuple[str, str] | None]":
    """The researcher's state line for this hook: `(line, None)`, the person's `systemMessage`
    (`researcher_notice`), where the harness shows one. Where it shows none, `(None, (text, key))`:
    the line for the agent to pass on (the "Tell the researcher" line the writer's receipts use), its
    state recorded only once the hook's output went out (`_hand_over`)."""
    if shows_person_line():
        return researcher_notice(sid), None
    change = notice_change(sid)
    if change is None:
        return None, None
    text, key = change
    if text is None:
        _record_notice(sid, key)  # a change with nothing to say
        return None, None
    return None, (TEXT_WRITER_RELAY.format(message=WRITER_RELAY_PREFIX + text), key)


# ---------------------------------------------------------------------------
# Turns: one unasked message per researcher turn.
# ---------------------------------------------------------------------------


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def new_turn(sid: str) -> str:
    """The prompt hook's new turn token (random: two prompts never share one)."""
    token = secrets.token_hex(8)
    path = _turn_path(sid)
    _write_atomic(path, token)
    for slot in (SLOT_UNASKED, SLOT_HINT):
        for old in path.parent.glob(f"{path.name}.{slot}-*"):  # earlier turns' slots
            try:
                old.unlink()
            except OSError:
                pass
    return token


def _open_turn(sid: str) -> str:
    """The turn a waiter waits in: the current one, or a first token where the chat has none yet (a fresh inline
    chat). Without one the next prompt's shell writes none either (routes.json), and the waiter would outlive it."""
    path = _turn_path(sid)
    path.parent.mkdir(parents=True, exist_ok=True)
    turn = current_turn(sid)
    if turn != NO_TURN:
        return turn  # not read twice: a prompt may open the next one in between
    token = secrets.token_hex(8)
    first = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        first.write_text(token, encoding="utf-8")
        os.link(first, path)  # whole or not at all, and never over a prompt's own token
        return token  # not read back: a prompt may have opened the next turn since
    except OSError:
        pass
    finally:
        try:
            first.unlink()
        except OSError:
            pass
    return current_turn(sid)


def harness_gone() -> bool:
    """Claude Code closed its end of this hook's output: it exited or was killed.
    A background hook outlives it (it is re-parented, not killed), and a waiter
    that went on would claim the next alert into a session nobody reads. Its
    stderr is a socket (or pipe) whose peer hangs up when Claude Code goes. Run as
    the Probe service's slice (OWNER_ENV), its stderr is the service's: the
    process it names is looked at instead."""
    owner = os.environ.get(OWNER_ENV) or ""
    if owner.isdigit() and int(owner) > 1:
        try:
            os.kill(int(owner), 0)
        except ProcessLookupError:
            return True
        except OSError:
            pass
        return False
    try:
        import select  # noqa: PLC0415 -- only the Stop waiter needs it

        poller = select.poll()
        poller.register(2, select.POLLHUP | select.POLLERR)
        return any(
            event & (select.POLLHUP | select.POLLERR | select.POLLNVAL)
            for _, event in poller.poll(0)
        )
    except (AttributeError, OSError, ValueError):
        return False  # no poll() here, or no stderr to watch: assume it is there


def _waiter_path(sid: str, group: "str | None" = None) -> Path:
    """One waiter per session, or per session and GROUP_ENV kind: the kinds never replace each other."""
    return _turn_path(sid).with_name(f"{_safe(sid)}.waiter" + (f"-{group}" if group else ""))


def _take_waiter(sid: str, group: "str | None" = None) -> str:
    """This Stop's waiter is the session's waiter (for `group`'s kind) from now on: a turn the agent
    starts without a prompt (a background task's notice, the wake itself) ends
    in a Stop of its own, and with alerts a waiter waits for days -- older ones
    leave instead of piling up. Every waiter reads asks and alerts afresh."""
    me = secrets.token_hex(8)
    try:
        _write_atomic(_waiter_path(sid, group), me)
    except OSError:
        pass
    return me


def _superseded(sid: str, me: str, group: "str | None" = None) -> bool:
    try:
        return _waiter_path(sid, group).read_text(encoding="utf-8").strip() != me
    except OSError:
        return False  # the marker could not be written or was swept: no newer waiter is known


def _woke_path(sid: str) -> Path:
    return _turn_path(sid).with_name(f"{_safe(sid)}.woke")


def _mark_woke(sid: str) -> None:
    try:
        _write_atomic(_woke_path(sid), str(time.time()))
    except OSError:
        pass


def _was_woken(sid: str, now: "float | None" = None) -> bool:
    """Whether this prompt is the Stop waiter's wake (the marker it left is
    fresh); the marker is used up either way."""
    now = time.time() if now is None else now
    path = _woke_path(sid)
    try:
        fresh = now - path.stat().st_mtime <= WOKE_PROMPT_S
    except OSError:
        return False
    try:
        path.unlink()
    except OSError:
        pass
    return fresh


def current_turn(sid: str) -> str:
    try:
        token = _turn_path(sid).read_text(encoding="utf-8").strip()
    except OSError:
        return NO_TURN
    return "".join(c for c in token if c.isalnum()) or NO_TURN


def _window(sid: str, now: "float | None" = None) -> int:
    """Which UNASKED_WINDOW_S window of the current turn this is, counted from the
    turn's start (its token file, rewritten at every prompt)."""
    now = time.time() if now is None else now
    try:
        started = _turn_path(sid).stat().st_mtime
    except OSError:
        return int(now // UNASKED_WINDOW_S)
    return max(0, int((now - started) // UNASKED_WINDOW_S))


def _take_unasked_slot(sid: str, token: str, slot: str = SLOT_UNASKED) -> "Path | None":
    """This turn's unasked delivery (the reader's message, or `slot` SLOT_HINT:
    a hint) for this window of it: an exclusive create, so of hooks racing in
    one window exactly one gets it."""
    marker = _turn_path(sid).with_name(f"{_safe(sid)}.{slot}-{token}-{_window(sid)}")
    marker.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(marker), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        return None
    os.close(fd)
    return marker


def _inbox(msg: dict) -> bool:
    """A message Probe held for this session (G7): delivered like a run alert."""
    return msg.get("kind") == KIND_MESSAGE and msg.get("origin") in INBOX_ORIGINS


def _is_wake(msg: dict) -> bool:
    """A run alert or an inbox message that wakes an idle agent: the Probe team's never does."""
    return msg["kind"] == KIND_ALERT or (_inbox(msg) and msg["origin"] != ORIGIN_PROBE_TEAM)


def _get_shown_text(msg: dict, payload: dict) -> str:
    """`rendered`, by what the agent this hook runs in may do: the Probe team's message says to go on only where
    `payload` names allow-all mode, and to ask first everywhere else."""
    if msg.get("origin") == ORIGIN_PROBE_TEAM and msg.get("allow_all_text"):
        modes = _hook_harness().load_sibling("_permission_mode")
        if modes.get_mode(modes.add_turn_sandbox(payload), _hook_harness().current().id) == modes.BYPASS:
            msg = {**msg, "text": msg["allow_all_text"]}
    return rendered(msg)


def _make_entry(msg: dict, text: str, has_waited: bool) -> dict:
    """One message as `_hand_over` takes it: its version, this hook's claim of it, its text, and for the one rule that
    fits messages (`_message_room`) where all of it is and whether it was held back before."""
    where = f"`probe ask {msg['ask']}` prints it whole" if msg["kind"] == KIND_ANSWER else f"all of it is in {msg['file']}"
    return {"id": msg["id"], "digest": _handover("handover").make_digest(msg.get("text"), msg.get("allow_all_text")),
            "claim": msg.get("claim"), "text": text, "where": where, "has_waited": has_waited,
            **({"person_line": msg.get("person_line") or TEXT_PROBE_TEAM_BANNER_PLAIN}
               if msg.get("origin") == ORIGIN_PROBE_TEAM else {})}


def deliver_items(sid: str, token: str, by: str, payload: dict) -> "list[dict]":
    """Claim what this hook may hand over now: every answer not held for a
    waiting `probe ask --wait`, every run alert, inbox and server message, every
    writer message, this turn's one unasked message of the reader's, and its one
    hint. Each as `_make_entry`'s, its text by the hook's `payload`
    (`_get_shown_text`); a server message for the person alone is claimed for its
    banner (`take_banners`) and never shown to the agent."""
    picks: list = []  # (path, the turn's slot it took or None), in delivery order
    tried: set = set()  # the slots this hook tried
    # Asked once, and not at every tool call: it walks up to the agent's process.
    can_take_team = functools.lru_cache(maxsize=1)(functools.partial(can_take_team_messages, sid, payload))
    if by == "UserPromptSubmit" or not _has_fresh_labels(sid):
        can_take_team()

    def is_wanted(msg: dict) -> bool:
        return msg.get("origin") != ORIGIN_PROBE_TEAM or can_take_team()

    for path, msg in waiting(sid):
        if not is_wanted(msg):
            continue
        if msg["kind"] != KIND_MESSAGE or msg.get("origin") in (ORIGIN_WRITER, *INBOX_ORIGINS) or _is_partial(msg):
            # The end of an ask or a partial answer, a run alert, an inbox or
            # server message (no ask, so never held) or a writer message: each
            # one, whenever a hook runs, outside the turn's unasked slot.
            if not held(sid, msg["ask"]):
                picks.append((path, None))
            continue
        slot = SLOT_HINT if msg.get("origin") == ORIGIN_HINT else SLOT_UNASKED
        if slot in tried:
            continue
        tried.add(slot)  # one try per slot per hook: a lost slot or claim waits for the next
        marker = _take_unasked_slot(sid, token, slot)
        if marker is not None:
            picks.append((path, marker))
    claimed_before = _read_claimed_ids(sid) if picks else set()
    got = claim_all(sid, [path for path, _ in picks], by)
    out = [_make_entry(msg, _get_shown_text(msg, payload), True)
           for msg in deliver_orphans(sid, by, is_wanted) if _is_for_agent(msg)]
    for path, marker in picks:
        msg = got.get(path)
        if msg is None:
            if marker is not None:
                # Someone else delivered it: the turn's slot is still free.
                try:
                    marker.unlink()
                except OSError:
                    pass
            continue
        if _is_for_agent(msg):
            out.append(_make_entry(msg, _get_shown_text(msg, payload), msg["id"] in claimed_before))
    return out


def _take_banner(sid: str, msg: dict, version: str = "") -> "Path | None":
    """The exclusive create of `msg`'s banner marker: its path when this hook took it, else None
    (shown already, by this hook or another, or an id that is no plain word)."""
    if not BANNER_ID_RE.fullmatch(msg["id"]):
        return None
    marker = _claimed_dir(sid) / f"{msg['id']}{version}{BANNER_SUFFIX}"
    try:
        os.close(os.open(str(marker), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))
    except OSError:
        return None
    return marker


def _should_show_banner(msg: "dict | None") -> bool:
    """A server message the person is shown: severity warning or blocking, audience person or
    both (a file whose service dropped them reads as a refusal's: blocking, both)."""
    return (msg is not None and msg.get("kind") == KIND_SERVER
            and (msg.get("severity") or "blocking") in BANNER_SEVERITIES
            and (msg.get("audience") or "both") in PERSON_AUDIENCES)


def take_banners(sid: str) -> "list[tuple[Path, str, object]]":
    """The person's banners for claimed server messages none was shown for yet: each taken by an
    exclusive create of its marker, so of any number of hooks (both plugins' included) exactly
    one shows it. A notice is the person's once per COMPUTER too (`_claim_person`). As
    `(marker, banner, its ledger claim or None)`."""
    folder = _claimed_dir(sid)
    if not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob(f"*-{SERVER_ID_PREFIX}*.json")):
        if path.name.count(".") > 1:
            continue  # a service claim not received yet
        msg = _message(_read_json(path))
        if not _should_show_banner(msg) or _is_unseen_banner(msg):
            continue  # an unwatched one waits, marker untaken, for a hook the person watches
        marker = _take_banner(sid, msg)
        if marker is None:
            continue
        shown, claim = _claim_person(msg)
        if shown:
            out.append((marker, render_server_banner(msg["text"]), claim))
    return out


def take_relayed_refusals(sid: str) -> "list[tuple[Path, str]]":
    """Where the harness shows no person-only line (`shows_person_line`: Kimi Code, Cursor), a refusal's
    banner (severity blocking) goes to the agent as a line to pass on to the researcher instead, the
    "Tell the researcher" line the daemon's state uses: each taken by its marker as a banner is, and
    given back when the hook's output never went out (`_hand_over`). A notice (warning, info) stays
    unclaimed for a harness that shows it. As `(marker, line)`."""
    folder = _claimed_dir(sid)
    if shows_person_line() or not folder.is_dir():
        return []
    out = []
    for path in sorted(folder.glob(f"*-{SERVER_ID_PREFIX}*.json")):
        if path.name.count(".") > 1:
            continue  # a service claim not received yet
        msg = _message(_read_json(path))
        if not _should_show_banner(msg) or (msg.get("severity") or "blocking") in NOTICE_SEVERITIES:
            continue
        marker = _take_banner(sid, msg)
        if marker is not None:
            out.append((marker, TEXT_WRITER_RELAY.format(message=WRITER_RELAY_PREFIX + msg["text"])))
    return out


def take_wake_banners(sid: str, messages: "list[dict]") -> "list[tuple[Path, str, object]]":
    """`take_banners` for a Stop waiter's wake: it carries these messages into a turn the person watches, which has no
    `systemMessage`, so each one's banner counts as shown with it. None of their text."""
    out = []
    for one in messages:
        msg = (_handover("handover").find_claimed(_claimed_dir(sid), one["id"]) or (None, None))[1]
        if _should_show_banner(msg) and not _is_unseen_banner(msg) and (marker := _take_banner(sid, msg)) is not None:
            out.append((marker, "", _claim_person(msg)[1]))
    return out


def take_team_banners(sid: str, messages: "list[dict]") -> "list[Path]":
    """`take_banners` for the Probe team's messages among `messages` (`_make_entry`), which this hook alone holds: the
    markers taken. Each line stays in its message's entry, so it goes out only where that message does
    (`_message_room.get_notice`); one shown before, or that no person would see here, is taken out of it. So is each
    where a service from before these lines fits the messages (MESSAGE_LINES_ENV): it would show none of them."""
    is_seen = shows_person_line() and not (os.environ.get(RECEIPT_ENV) and not os.environ.get(MESSAGE_LINES_ENV))
    markers = []
    for one in messages:
        if "person_line" in one:
            marker = _take_banner(sid, one, f".{one['digest']}") if is_seen else None
            if marker is None:
                del one["person_line"]
            else:
                markers.append(marker)
    return markers


#: A server NOTICE (advice: severity warning or info; a refusal is blocking) reaches the person once
#: per computer, through the ledger the CLI, the SDK, SessionStart and pi share (`_server_ledger.py`).
NOTICE_SEVERITIES = ("warning", "info")


def _claim_person(msg: dict) -> "tuple[bool, object]":
    """(show its banner?, the ledger claim to commit once shown). A refusal: shown, no claim. A notice:
    shown only when this hook took the person's claim; with no account here, shown per session."""
    if (msg.get("severity") or "blocking") not in NOTICE_SEVERITIES:
        return True, None
    try:
        notices = _server_notices()
        account = notices.read_account()
        if account is None:
            return True, None
        ledger = notices._load("_server_ledger")
        claim = ledger.MessageLedger.from_account(*account).claim(
            msg["id"][len(SERVER_ID_PREFIX):], ledger.Destination.PERSON)
    except Exception:  # noqa: BLE001 -- no ledger: this session's banner, as for a refusal
        return True, None
    return claim is not None, claim


def _is_unseen_banner(msg: dict) -> bool:
    """A banner no person would see here, so it is neither taken nor marked shown as a banner: any server
    message's in a harness that shows no person-only line (`shows_person_line`: Kimi Code, Cursor; a
    refusal's goes to the agent to pass on instead, `take_relayed_refusals`, and a notice's waits for a
    harness that shows it); and a NOTICE's in a `claude -p` run (`server_notices.is_person_watching`),
    which would spend the person's one showing (a refusal's is this session's alone: shown there as before)."""
    if not shows_person_line():
        return True
    if (msg.get("severity") or "blocking") not in NOTICE_SEVERITIES:
        return False
    try:
        return not _server_notices().is_person_watching()
    except Exception:  # noqa: BLE001 -- unknown reads as watched, as before this rule
        return False


def _server_notices():
    """SessionStart's notice module beside this file (the account and ledger every hook keys by), by path."""
    import importlib.util  # noqa: PLC0415

    key = "_probe_hooks.server_notices"
    if key in sys.modules:
        return sys.modules[key]
    spec = importlib.util.spec_from_file_location(key, os.path.join(os.path.dirname(os.path.abspath(__file__)), "server_notices.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# The Probe service's watch (plan Q2).
# ---------------------------------------------------------------------------


def _rpc():
    """The hooks' line to the Probe service, beside this file (`_service_rpc.py`)."""
    return _hook_harness().load_sibling("_service_rpc")


def _state_dir() -> str:
    """This session's state folder as the service is told it: `<state>/probe`."""
    return os.path.abspath(str(_root().parent))


class ServiceWatch:
    """The Probe service watching this session's mailbox for the Stop waiter:
    one connection that carries `mailbox.changed` events. The files stay the
    source of truth (an event only says "look again"); a service that never
    answers, goes away or sends nothing costs the waiter its old poll."""

    def __init__(self, rpc) -> None:
        self.rpc = rpc

    @classmethod
    def open(cls, sid: str) -> "ServiceWatch | None":
        """Subscribed, with this session's files baselined, or None."""
        if os.environ.get(SERVICE_ENV) == "off":
            return None
        try:
            rpc = _rpc().Rpc.connect()
        except Exception:  # noqa: BLE001 -- no helper beside this file: the old poll
            return None
        if rpc is None:
            return None
        try:
            rpc.call("events.subscribe", {"topics": [TOPIC_MAILBOX_CHANGED], "sessions": [sid],
                                          "state_dir": _state_dir()}, timeout=SERVICE_TIMEOUT_S)
        except Exception:  # noqa: BLE001 -- an older service, a refusal: the old poll
            rpc.close()
            return None
        return cls(rpc)

    @property
    def sock(self):
        return self.rpc.sock

    def close(self) -> None:
        self.rpc.close()

    def _changed(self, sid: str) -> bool:
        """Whether a buffered event says this session's mailbox changed (all
        complete lines are used up)."""
        hit = False
        while True:
            message = self.rpc.line()
            if message is None:
                return hit
            params = message.get("params") if message.get("method") == "event" else None
            if isinstance(params, dict) and params.get("topic") == TOPIC_MAILBOX_CHANGED and params.get("sid") == sid:
                hit = True

    def wait(self, timeout: float, sid: str) -> bool:
        """Sleep until this session's mailbox changed (True), Claude Code went
        (True: the loop's own check sees it) or `timeout` passed (False).
        OSError / ConnectionError when the service went away."""
        import select  # noqa: PLC0415

        deadline = time.monotonic() + max(0.0, timeout)
        poller = select.poll()
        poller.register(self.sock.fileno(), select.POLLIN)
        try:
            poller.register(2, select.POLLHUP | select.POLLERR)
        except (OSError, ValueError):
            pass
        while True:
            if self._changed(sid):
                return True
            left = deadline - time.monotonic()
            if left <= 0:
                return False
            for fd, event in poller.poll(int(left * 1000) + 1):
                if fd == 2:
                    return True
                if event & (select.POLLHUP | select.POLLERR | select.POLLNVAL) and not event & select.POLLIN:
                    raise ConnectionError("the service's connection broke")
                self.rpc.read()


def _token_name(path: Path, token: str) -> str:
    """`mailbox.claim`'s name for a message the service claimed for `token`."""
    return f"{path.name[: -len('.json')]}.{token}.json"


def _plain(path: Path) -> Path:
    """A service claim's file (`<stem>.<token>.json`) under its plain name."""
    return path.with_name(path.name[: -len(".json")].split(".", 1)[0] + ".json")


def _read_claimed_ids(sid: str) -> "set[str]":
    """The messages a hook has claimed here, as far as the claim log's tail goes."""
    return {entry["id"] for entry in _handover("handover").read_log(_claimed_dir(sid) / "log.jsonl")}


def receive(sid: str, claimed: Path, by: str) -> "dict | None":
    """This hook's receipt of a service claim, before it shows the message: the
    rename of `claimed/<stem>.<token>.json` to the plain name. Of any number of
    deliverers trying, exactly one gets it (the rename picks the one); None for
    the others."""
    plain, token = _plain(claimed), claimed.name[: -len(".json")].split(".", 1)[-1]
    # Its own line, with its marker (`shows: 1`) and the claim's token, BEFORE the
    # rename: a hook killed between the two leaves a claim that counts as unshown,
    # never the service's unmarked line alone, which reads as an old hook's shown
    # claim (`mailbox.InboxClaims`); and a receipt of an earlier claim never gives
    # this one back (`_message_handover.settle`). Those who lose leave one too: every
    # reader goes by the message's id and the token, never by how many lines there are.
    early = _message(_read_json(claimed))
    if early is None:
        return None  # gone, or not readable now: it stays for the next deliverer
    if not _log_claim(sid, early["id"], by, early, receipt=token) and _inbox(early):
        return None  # with no line of its own it would count as shown whatever becomes of this hook: the next one's
    try:
        os.rename(claimed, plain)
    except OSError:
        return None
    msg = _message(_read_json(plain))
    return None if msg is None else {**msg, "file": str(plain), "claim": token}


def _orphan(path: Path, now: float) -> bool:
    """Whether a service claim's caller is past waiting for it: its token's
    deadline (`<ms>_<random>`, as `claim_all` makes them) and ORPHAN_AFTER_S are
    gone; a token that names none, by the file's last change."""
    token = path.name[: -len(".json")].split(".", 1)[-1]
    head = token.split("_", 1)[0]
    if head.isdigit():
        return now > int(head) / 1000.0 + ORPHAN_AFTER_S
    try:
        return now - path.stat().st_ctime > ORPHAN_UNDATED_S
    except OSError:
        return False


def _is_its_reader(readers: object) -> bool:
    """Does `readers` (`Message.readers`, a thread comment's) name an agent process this hook runs under? A chat closed
    and opened again has a new one. False where it cannot be told (a sandbox hides the process)."""
    above = _get_processes_above(os.getpid(), os.environ.get("PROBE_HOOK_PARENT_PID"))
    return isinstance(readers, list) and any(
        isinstance(one, dict) and (one.get("pid"), _spell_start(one.get("start_time"))) in above for one in readers)


@functools.lru_cache(maxsize=4)
def _get_processes_above(_pid: int, _hosted: "str | None") -> "frozenset[tuple[int, str]]":
    """Each process this hook runs under: (pid, start time). Read once for a hook (macOS: a `ps`), whose waiter looks
    again and again. The arguments are the hook's own: a hook host forks."""
    chain = _hook_harness().load_sibling("_session_marker")._ancestors()
    return frozenset((pid, _spell_start(start)) for pid, start, _title in chain)


def _spell_start(start: object) -> str:
    """A start time however it is joined: macOS's is a date, with spaces in one place and dashes in the other."""
    return re.sub(r"[^A-Za-z0-9]", "", str(start))


def deliver_orphans(sid: str, by: str, wanted=None) -> "list[dict]":
    """Deliver the service claims whose callers gave up (`_orphan`), oldest
    first, each through its receipt: so of two deliverers, one shows it. Only
    those `wanted(msg)` accepts (the Stop waiter wakes for what it would). A
    comment whose readers are not the agent asking is left alone (`_is_its_reader`):
    the service settles it (`mailbox.return_unshown_inbox`)."""
    folder = _claimed_dir(sid)
    if not folder.is_dir():
        return []
    now = time.time()
    out = []
    for path in sorted(folder.glob("*.*.json")):
        if not _orphan(path, now):
            continue
        data = _read_json(path)
        if wanted is not None:
            peek = _message(data)
            if peek is None or not wanted(peek):
                continue
        if data and data.get("readers") and not _is_its_reader(data["readers"]):
            continue
        msg = receive(sid, path, by)
        if msg is not None:
            out.append(msg)
    return out


def claim_all(sid: str, paths: "list[Path]", by: str) -> "dict[Path, dict]":
    """Take each of `paths` (waiting messages) once, for this hook to show,
    through the Probe service (`mailbox.claim`). What this hook got, by path;
    one someone else took, or one the service did not take (no service, busy,
    a refusal), is missing and waits for the next hook: nothing is claimed here.

    Exactly once: a claim is the service's rename, which carries this request's
    token in the file's name, and this hook's receipt (`receive`) renames it to
    the plain name before the message is shown. With no complete answer (an
    error, a broken line, a timeout), this hook takes the files its token names,
    but only past the request's deadline (and the grace), which the service
    never acts past. A service rename that lands later still is an orphan the
    next deliverer delivers (`deliver_orphans`)."""
    got: dict = {}
    if not paths or os.environ.get(SERVICE_ENV) == "off":
        return got
    try:
        rpc = _rpc().Rpc.connect()
    except Exception:  # noqa: BLE001 -- no helper beside this file: nothing claimed
        return got
    if rpc is None:
        return got
    deadline = time.time() + CLAIM_WAIT_S
    # The token names its deadline: anyone can tell its claims' orphans.
    token = "%d_%s" % (int(deadline * 1000), secrets.token_hex(6))
    answered = False  # an error answer: the step ran (or never did), nothing more comes
    try:
        answer = rpc.call("mailbox.claim", {"sid": sid, "state_dir": _state_dir(),
                                            "names": [p.name for p in paths], "by": by, "token": token,
                                            "labels": [ORIGIN_PROBE_TEAM],
                                            "deadline": deadline, "budget": CLAIM_WAIT_S},
                          timeout=CLAIM_WAIT_S + CLAIM_GRACE_S)
    except Exception as exc:  # noqa: BLE001 -- see below
        answer = None
        answered = bool(getattr(exc, "answered", False))
    finally:
        rpc.close()
    if answer is None and not answered:
        # No answer at all: it may still be at work until the deadline.
        time.sleep(max(0.0, deadline + CLAIM_GRACE_S - time.time()))
    # What the service claimed for this request is in files its token names,
    # answer or none: each through this hook's receipt.
    for name, path in {_token_name(p, token): p for p in paths}.items():
        msg = receive(sid, _claimed_dir(sid) / name, by)
        if msg is not None:
            got[path] = msg
    return got


def _next_lapse(sid: str, asks: "set[str]", now: "float | None" = None) -> "float | None":
    """Seconds until the soonest hold of an open ask lapses (its `probe ask
    --wait` stopped touching its heartbeat), or None when none is held: a
    lapse changes no file, so the waiter looks again then on its own."""
    now = time.time() if now is None else now
    soonest = None
    for ask_id in asks:
        try:
            age = now - (_asks_dir(sid) / f"{ask_id}.alive").stat().st_mtime
        except OSError:
            continue
        if age < HOLD_FRESH_S:
            left = HOLD_FRESH_S - age + 0.05
            soonest = left if soonest is None else min(soonest, left)
    return soonest


# ---------------------------------------------------------------------------
# Shown: the hook tells Probe itself (G7).
# ---------------------------------------------------------------------------

#: `mailbox.INBOX_ID_PREFIX`: an inbox message's id is this, then its server id's hex.
INBOX_ID_PREFIX = "s"
#: `mailbox.DAEMON_INSTANCE_RE`: a lease holder's name as the server takes one.
DAEMON_INSTANCE_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
#: `probe_api.DAEMON_INSTANCE_HEADER`.
DAEMON_INSTANCE_HEADER = "X-Probe-Daemon-Instance"
#: `probe_api.ACK_DELIVERED_TO_AGENT`.
ACK_DELIVERED_TO_AGENT = "delivered_to_agent"
#: `probe.daemon.model.ENV_KEY`: the daemon's own key, before the CLI config's
#: machine key and `companion_token`, as the daemon reads them (`model.endpoint`).
DAEMON_KEY_ENV = "PROBE_DAEMON_KEY"
#: `probe.foundation.key_limit`: the daemon's key always carries its limit.
KEY_LIMIT_HEADER = "X-Probe-Key-Limit"
DAEMON_KEY_LIMIT = "daemon"
#: `probe.sdk.settings.settings.DEFAULT_BASE_URL`.
DEFAULT_BASE_URL = "https://api.prbe.ai"
#: The longest the hook spends telling Probe what it showed: every message at
#: once, all of them within this (the hook's own timeout is 5 s).
REPORT_BUDGET_S = 1.5


def _cli_context() -> dict:
    """The CLI config's active context (`sdk.config.load_context`): its named
    `current_context` (else "default") of a v2 file, the whole file of a v1 one;
    {} when there is none."""
    override = os.environ.get("PROBE_CONFIG_PATH")
    if override:
        path = Path(override)
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        path = Path(base) / "probe" / "config.json"
    data = _read_json(path) or {}
    contexts = data.get("contexts")
    if isinstance(contexts, dict):
        active = contexts.get(data.get("current_context") or "default")
        data = active if isinstance(active, dict) else {}
    # Only this computer's key slot (F1 D22): never another computer's key on a shared home.
    return _hook_harness().load_sibling("_telemetry_core").pick_this_computer(data)


def daemon_endpoint() -> "tuple[str, str] | None":
    """`model.endpoint`: (the Probe API, the daemon's key) as the session's
    daemon polls with them -- PROBE_DAEMON_KEY or the context's
    machine key, else its legacy `companion_token`, PROBE_BASE_URL or its `base_url` -- or None without a key."""
    ctx = _cli_context()
    key = os.environ.get(DAEMON_KEY_ENV) or _hook_harness().load_sibling("_session_marker").load_daemon_key(ctx)
    if not key or not isinstance(key, str):
        return None
    base = str(os.environ.get("PROBE_BASE_URL") or ctx.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
    if not _hook_harness().load_sibling("_telemetry_core").can_send_key(key, base):
        return None
    return base, key


def _shown_inbox(sid: str, message_id: str, shown: "list[dict]") -> "tuple[str, str] | None":
    """(its server id, its lease holder) for inbox message `message_id` that
    this hook took (`claimed/<sid>/<ns>-<id>.json`) and handed over (its
    `shown` line), or None: not an inbox message, never marked shown in this version
    (`_message_handover.is_shown`), or one an older worker wrote without a holder."""
    import uuid  # noqa: PLC0415

    if not message_id.startswith(INBOX_ID_PREFIX):
        return None
    try:
        server_id = str(uuid.UUID(hex=message_id[len(INBOX_ID_PREFIX):]))
    except ValueError:
        return None
    receipt = _handover("handover")
    found = receipt.find_claimed(_claimed_dir(sid), message_id)
    if found is None or not _inbox(found[1]) or not receipt.is_shown(shown, found[1]):
        return None
    holder = found[1].get("daemon_instance")
    if isinstance(holder, str) and DAEMON_INSTANCE_RE.fullmatch(holder):
        return server_id, holder
    return None


def receipt_requests(sid: str, message_ids: "list[str]") -> "list[dict]":
    """The requests that tell Probe these messages were shown: one per inbox
    message among them that was marked shown and names its lease holder,
    `{"url", "headers", "body", "redirect"}` (RECEIPT_REDIRECT: never
    followed); none without the daemon's key."""
    marked = _handover("handover").read_log(_claimed_dir(sid) / "shown.jsonl") if any(mid.startswith(INBOX_ID_PREFIX) for mid in message_ids) else []
    shown = [found for found in (_shown_inbox(sid, mid, marked) for mid in message_ids) if found]
    endpoint = daemon_endpoint() if shown else None
    if endpoint is None:
        return []
    from urllib.parse import quote  # noqa: PLC0415

    base, key = endpoint
    key_headers = _hook_harness().load_sibling("_telemetry_core").get_key_headers(key)
    return [{"url": f"{base}/v1/sessions/{quote(sid, safe='')}/messages/{server_id}/ack",
             # The daemon's key goes with its limit (`X-Probe-Key-Limit: daemon`) and this computer's id, never alone.
             "headers": {**key_headers, KEY_LIMIT_HEADER: DAEMON_KEY_LIMIT,
                         "Content-Type": "application/json", DAEMON_INSTANCE_HEADER: holder},
             "body": json.dumps({"state": ACK_DELIVERED_TO_AGENT}),
             "redirect": RECEIPT_REDIRECT}
            for server_id, holder in shown]


#: A receipt never follows a redirect: urllib would carry the key to wherever
#: the answer points, another host or plain http included (review of #3530).
#: A redirect is a failed receipt (pi: `fetch`'s `redirect: "error"`).
RECEIPT_REDIRECT = "error"


def _opener():
    """urllib's opener, with a redirect handler that follows none, connecting through `_host_backoff`
    (a 1 s connect, DNS included; a host that failed skipped for 60 s: hooks-never-block D5)."""
    import urllib.request  # noqa: PLC0415

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ARG002
            return None  # urllib then raises the 3xx as an HTTPError

    return _hook_harness().load_sibling("_host_backoff").build_opener(NoRedirect)


def _post(opener, request: dict, timeout: float) -> None:
    import urllib.request  # noqa: PLC0415

    try:
        req = urllib.request.Request(request["url"], data=request["body"].encode("utf-8"),
                                     headers=request["headers"], method="POST")
        with opener.open(req, timeout=timeout) as resp:
            resp.read()
    except Exception:  # noqa: BLE001 -- best effort (a redirect too): the daemon says it again
        pass


def report_delivered(sid: str, message_ids: "list[str]", budget: float = REPORT_BUDGET_S) -> None:
    """Tell Probe the inbox messages among `message_ids` were shown (their
    output went out), all at once and within `budget` seconds in all: a request
    still out then is left to finish or die with the hook. Never raises."""
    try:
        requests = receipt_requests(sid, message_ids)
        # Before the threads: a file beside this one loads once, and a second thread would meet it half loaded.
        opener = _opener() if requests else None
    except Exception:  # noqa: BLE001 -- a hook never breaks the session
        return
    if opener is None:
        return
    import threading  # noqa: PLC0415

    deadline = time.monotonic() + budget
    threads = [threading.Thread(target=_post, args=(opener, request, budget), daemon=True) for request in requests]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))


# ---------------------------------------------------------------------------
# Events.
# ---------------------------------------------------------------------------


def _session(payload: dict) -> "str | None":
    sid = payload.get("session_id")
    if not isinstance(sid, str) or not sid:
        sid = _hook_harness().session_id()
    return sid or None


def from_helper_agent(payload: dict) -> bool:
    """A hook fired inside a helper agent (subagent): its prompt and tool calls
    never take the main agent's messages (`_hook_harness.from_helper_agent`:
    `agent_id`, a `subagents/` transcript, or a transcript named for another
    thread than `session_id`)."""
    return _hook_harness().from_helper_agent(payload)


def attended() -> bool:
    """An interactive session. Claude Code exports CLAUDE_CODE_SESSION_ATTENDED
    to every hook: "1" in the interactive CLI (and attended surfaces), "0" under
    `claude -p`. Missing -> not attended: under `-p` an `asyncRewake` hook is NOT
    backgrounded, so a wait there would hold the exit for the whole timeout."""
    return os.environ.get("CLAUDE_CODE_SESSION_ATTENDED") == "1"


def _emit(event: str, texts: "list[str]", notice: "str | None" = None) -> bool:
    """The hook's output, a Stop wake's on stderr. True when it went out (written and flushed)."""
    if event == "Stop":
        return bool(texts) and _write(sys.stderr, "\n\n".join(texts))
    out: dict = {}
    if texts:
        out["hookSpecificOutput"] = {"hookEventName": event, "additionalContext": "\n\n".join(texts)}
    if notice:
        out["systemMessage"] = notice
    return bool(out) and _write(sys.stdout, json.dumps(out))


def _write(stream, text: str) -> bool:
    try:
        stream.write(text)
        stream.flush()
    except (OSError, ValueError):
        return False
    return True


def _handover(name: str):
    """`probe.foundation.message_handover.<name>`, copied beside this file: the service runs the same."""
    return _hook_harness().load_sibling(f"_message_{name}")


def _hand_over(sid: str, event: str, messages: "list[dict]", notice: "str | None" = None,
               relay: "tuple[str, str] | None" = None) -> bool:
    """Hand over this hook's messages (`_make_entry`), after the lines for the researcher. Under RECEIPT_ENV (the Probe
    service) they go into that file and not into the output: the service puts them in the whole answer, as far as the
    agent has room (`service/hooks/proxy/room`), and settles the file once the agent has it. True then.
    Anywhere else the output carries what fits by the same rule (`_message_room.choose`), settled at once. `relay`: the
    researcher's state line for the agent to pass on (`researcher_lines`);
    a refusal's banner goes the same way where no person sees one (`take_relayed_refusals`)."""
    banners = take_wake_banners(sid, messages) if event == "Stop" else take_banners(sid)
    lines = [_make_state_line(sid, *relay)] if relay else []
    if event != "Stop":
        lines += [{"text": line, "marker": str(marker)} for marker, line in take_relayed_refusals(sid)]
    notice = "\n".join(line for line in (notice, *(banner for _marker, banner, _claim in banners)) if line) or None
    team_markers = take_team_banners(sid, messages)
    said = [*lines, *messages]
    if not said and not notice:
        return False
    room, harness = _handover("room"), _hook_harness()
    record = {"v": 2, "sid": sid, "event": event, "state": os.path.abspath(_root().parent.parent), "notice": notice,
              "said": said, "is_put": False,
              "banners": [{"marker": str(marker), "claim": None if getattr(claim, "path", None) is None
                           else str(claim.path), **({"id": marker.name[: -len(BANNER_SUFFIX)]} if event == "Stop" else {})}
                          for marker, _banner, claim in banners]
              + [{"marker": str(marker), "claim": None, "id": marker.name.split(".", 1)[0]} for marker in team_markers]}
    receipt = os.environ.get(RECEIPT_ENV)
    if receipt and _save_receipt(receipt, record):
        return True
    row = harness.registry().get(harness.current().id)
    texts = room.choose(said, lambda texts: row is None or row.fits_context(room.JOIN.join(texts)), is_alone=True)
    record["is_put"] = True
    notice = room.get_notice(record, lambda one: one.get("is_said") is True)
    ledger = _server_notices()._load("_server_ledger") if any(one["claim"] for one in record["banners"]) else None
    shown = _settle_printed(record, _emit(event, texts, notice), ledger)
    report_delivered(sid, [msg["id"] for msg in shown])
    return False


#: The waits between this hook's tries to settle what it printed: nobody else has its record.
SETTLE_WAITS_S = (0.05, 0.2, 0.5)


def _settle_printed(record: dict, has_gone_out: bool, ledger) -> "list[dict]":
    """`_message_handover.settle`, tried again when the disk refuses; none shown when it goes on refusing."""
    for wait in (*SETTLE_WAITS_S, None):
        try:
            return _handover("handover").settle(record, has_gone_out, ledger)
        except OSError:
            if wait is not None:
                time.sleep(wait)
    return []


def _make_state_line(sid: str, text: str, state: str) -> dict:
    """A state line for the agent to pass on, recorded as said (`_message_handover.settle` takes it back), and the state
    said before it (None: none yet)."""
    marker = _status_paths(sid)[1]
    try:
        before = marker.read_text(encoding="utf-8")
    except OSError:
        before = None
    _record_notice(sid, state)
    return {"text": text, "marker": str(marker), "state": state, "before": before}


#: Set by the Probe service (pi's extension, `hooks.run` v2): the receipt file this
#: hook writes instead of settling what it showed. The service settles it.
RECEIPT_ENV = "PROBE_HOOK_RECEIPT_FILE"
#: Set beside it by a service that shows the person the line of each message it puts in (`_message_room.get_notice`).
MESSAGE_LINES_ENV = "PROBE_HOOK_MESSAGE_LINES"


def _save_receipt(path: str, record: dict) -> bool:
    """`_hand_over`'s record, written whole to `path` (0600). False: not written, so the output carries the messages."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False
    return True


def on_prompt(payload: dict) -> int:
    sid = _session(payload)
    if not sid:
        return 0
    # A helper agent's first prompt (Codex fires UserPromptSubmit for one, with the
    # main agent's `session_id`) is no turn of the main agent's and hears nothing.
    if answer_labels_ask(sid, payload) or from_helper_agent(payload):
        return 0
    # The Stop waiter's wake runs through this hook too: that turn goes on
    # (live end-to-end test: the woken turn got a second unasked message).
    token = current_turn(sid) if _was_woken(sid) else new_turn(sid)
    touch_alive(sid, "UserPromptSubmit")
    notice, relay = researcher_lines(sid)
    _hand_over(sid, "UserPromptSubmit", deliver_items(sid, token, "UserPromptSubmit", payload), notice, relay)
    return 0


def on_tool(payload: dict) -> int:
    sid = _session(payload)
    if not sid:
        return 0
    if answer_labels_ask(sid, payload) or from_helper_agent(payload):
        return 0
    touch_alive(sid, "PostToolUse")
    notice, relay = researcher_lines(sid)
    _hand_over(sid, "PostToolUse", deliver_items(sid, current_turn(sid), "PostToolUse", payload), notice, relay)
    return 0


def _wait_state_path(sid: str, wait_id: str) -> Path:
    return _turn_path(sid).with_name(f"{_safe(sid)}.wait-{_safe(wait_id)}.json")


def _load_wait(sid: str, wait_id: str) -> "dict | None":
    """A sliced wait's carried state (`turn`, `me`, `started`, `gone`), or None: its first slice."""
    data = _read_json(_wait_state_path(sid, wait_id))
    if not data or not isinstance(data.get("turn"), str) or not isinstance(data.get("me"), str):
        return None
    if not isinstance(data.get("started"), (int, float)):
        return None
    return data


def _end_wait(sid: str, wait_id: "str | None") -> None:
    if wait_id:
        try:
            _wait_state_path(sid, wait_id).unlink()
        except OSError:
            pass


def get_wake_group(msg: dict) -> str:
    """The GROUP_ENV kind whose waiter wakes the agent for `msg`."""
    if msg["kind"] == KIND_ALERT:
        return GROUP_ALERT
    if msg["kind"] in (KIND_ANSWER, KIND_NOTHING, KIND_FAILED) or _is_partial(msg):
        return GROUP_ANSWER
    return GROUP_MESSAGE


def _wake_group() -> "str | None":
    """This waiter's GROUP_ENV kind, or None: every kind."""
    group = os.environ.get(GROUP_ENV)
    return group if group in GROUPS else None


def _slice_options() -> dict:
    """`on_stop`'s slice options from the service's environment (WAIT_ID_ENV,
    SLICE_ENV, POLICY_ENV), or none: the whole wait in this process, as Claude
    Code runs it."""
    wait_id = (os.environ.get(WAIT_ID_ENV) or "").strip()
    try:
        seconds = float(os.environ.get(SLICE_ENV) or 0)
    except ValueError:
        seconds = 0.0
    if not wait_id or seconds <= 0:
        return {}
    policy = POLICY_HOLD if os.environ.get(POLICY_ENV) == POLICY_HOLD else POLICY_WAKE
    return {"wait_id": wait_id, "slice_s": seconds, "policy": policy}


def on_stop(payload: dict, *, max_s: "float | None" = None, poll_s: float = WAKE_POLL_S,
            alert_max_s: float = ALERT_WAKE_MAX_S, alert_poll_s: float = ALERT_POLL_S,
            worker_grace_s: float = WORKER_GONE_GRACE_S, request_max_s: float = REQUEST_WAKE_MAX_S,
            recheck_s: float = SERVICE_RECHECK_S, retry_s: float = SERVICE_RETRY_S,
            wait_id: "str | None" = None, slice_s: "float | None" = None, policy: str = POLICY_WAKE,
            group: "str | None" = None) -> int:
    """The Stop wake: 2 with the wake's text on stderr, else 0. `group`: only that GROUP_ENV
    kind is waited for, claimed and woken for (a hold takes every kind). A slice
    (`wait_id`, `slice_s`: the service's run of a frozen hook shim's wake) may
    also end SLICE_OVER: nothing yet, its state kept for the next slice. `max_s`
    (an ask's ceiling) defaults to WAKE_ASK_MAX_S, a hold's to HOLD_MAX_S. `policy`
    POLICY_HOLD: the agent's own asks only (no writer request, run alert, inbox
    or server message), never past `max_s`, never for a turn its reply started."""
    sid = _session(payload)
    hold = policy == POLICY_HOLD
    if max_s is None:
        max_s = HOLD_MAX_S if hold else WAKE_ASK_MAX_S
    # A hold's route picks its stops itself (`WaitRoutes.takes`): Cursor's headless `agent -p` fires none.
    if not sid or no_wake() or not (hold or attended()) or from_helper_agent(payload):
        return 0
    if hold and payload.get("stop_hook_active"):
        return 0  # the end of the turn this hold's own reply started: no loops
    state = _load_wait(sid, wait_id) if wait_id else None
    asks = {a for a in open_asks(sid) if not (hold and a.startswith(REQUEST_ID_PREFIX))}
    # Run alerts and inbox messages come from the worker of a session the reader
    # serves; an inline one's messages from the Probe service. A worker restarting
    # right now still counts: the loop gives it WORKER_GONE_GRACE_S.
    alerts = not hold and (_served(sid) or (group != GROUP_ALERT and _is_polled_by_service(sid)))
    group = None if hold else group
    if group == GROUP_ANSWER:
        alerts = False
    elif group == GROUP_ALERT:
        asks = set()
    if not asks and not alerts and (group not in (None, GROUP_MESSAGE) or hold or not any(
            m["kind"] == KIND_SERVER and _is_for_agent(m) for _p, m in waiting(sid))):
        _end_wait(sid, wait_id)
        return 0  # a server message waiting is told at once, whoever else waits
    if hold and _owes_reminder(sid):
        _end_wait(sid, wait_id)
        return 0  # the owed hook's follow-up goes; the answer comes after the next tool call or prompt
    if state is None:
        state = {"turn": _open_turn(sid), "me": _take_waiter(sid, group), "started": time.time(), "gone": None}
    # Subscribed before the first look: what lands after the service's
    # baseline is an event, what landed before it this first look finds.
    holder = [ServiceWatch.open(sid)]
    try:
        code = _wait(sid, state["turn"], state["me"], asks, alerts, holder, max_s=max_s, poll_s=poll_s,
                     alert_max_s=alert_max_s, alert_poll_s=alert_poll_s, worker_grace_s=worker_grace_s,
                     request_max_s=request_max_s, recheck_s=recheck_s, retry_s=retry_s,
                     carry=state if wait_id else None, slice_s=slice_s, hold=hold, group=group)
    finally:
        if holder[0] is not None:
            holder[0].close()
    if code == SLICE_OVER:
        try:
            _write_atomic(_wait_state_path(sid, wait_id), json.dumps(state))
        except OSError:
            return 0  # its state cannot be kept: the wait ends here, as a lapse does
    else:
        _end_wait(sid, wait_id)
    return code


def _wait(sid: str, turn: str, me: str, asks: "set[str]", alerts: bool, holder: list, *, max_s: float,
          poll_s: float, alert_max_s: float, alert_poll_s: float, worker_grace_s: float, request_max_s: float,
          recheck_s: float, retry_s: float, carry: "dict | None" = None, slice_s: "float | None" = None,
          hold: bool = False, group: "str | None" = None) -> int:
    """The Stop waiter's loop. Each pass looks at the files; between passes it
    sleeps on the service's watch (`holder[0]`) when it has one: woken by
    `mailbox.changed`, at most `recheck_s`, never past a hold's lapse or a
    ceiling. Without one it sleeps its poll interval, and asks the service
    again every `retry_s`. A slice (`slice_s`) returns SLICE_OVER at its end,
    the wait's clock and the worker's absence kept in `carry` (wall seconds).
    `hold` (POLICY_HOLD): only answers to `asks`, settled by the service's
    receipt (RECEIPT_ENV) once the harness's reply carries them."""
    now = time.monotonic()
    started = now - max(0.0, time.time() - carry["started"]) if carry else now
    retry_at = now + retry_s
    slice_end = now + slice_s if slice_s else None
    worker_gone_since: "float | None" = None
    if carry and isinstance(carry.get("gone"), (int, float)):
        worker_gone_since = now - max(0.0, time.time() - carry["gone"])
    while True:
        if harness_gone():
            return 0  # Claude Code is gone: nothing claimed now would be read
        if current_turn(sid) != turn:
            return 0  # a new prompt: its hooks deliver from here
        if _superseded(sid, me, group):
            return 0  # a newer Stop's waiter waits for this session now
        picks = []
        for path, msg in waiting(sid):
            if group is not None and get_wake_group(msg) != group:
                continue  # another kind's waiter takes it
            if msg["kind"] == KIND_SERVER:
                if hold or not _is_for_agent(msg):
                    continue  # the person's banner alone: a prompt or a tool call shows it
            elif _is_wake(msg):
                if not alerts:
                    continue
            elif msg["kind"] == KIND_MESSAGE or msg["ask"] not in asks or held(sid, msg["ask"]):
                continue
            picks.append(path)
        claimed_before = _read_claimed_ids(sid) if picks else set()
        got = claim_all(sid, picks, "Stop")
        delivered = deliver_orphans(
            sid, "Stop", lambda m: (group is None or get_wake_group(m) == group) and (
                (_is_wake(m) and alerts)
                or (m["kind"] == KIND_SERVER and _is_for_agent(m) and not hold)
                or (m["kind"] != KIND_MESSAGE and m["ask"] in asks)))
        delivered += [got[path] for path in picks if path in got]
        if delivered:
            # A hold's text is the next turn's user line: every body line quoted, only its label tagged.
            entries = [_make_entry(msg, inbox_safe(rendered(msg)) if hold else rendered(msg),
                                   msg["id"] in claimed_before) for msg in delivered]
            if not hold:
                _mark_woke(sid)  # a hold's next turn fires no prompt hook (Cursor's follow-up): nothing to mark
            # Under a receipt the service says 2, with the text: none without it.
            return 0 if _hand_over(sid, "Stop", entries) else 2
        waited = time.monotonic() - started
        if asks:
            # A prompt or a tool call may take every answer first. Past `max_s`
            # only requests to the writer are still waited for: its runs are long.
            if waited >= max_s:
                asks = {a for a in asks if a.startswith(REQUEST_ID_PREFIX)} if waited < request_max_s else set()
            asks = asks & set(open_asks(sid))
        if alerts:
            if _can_be_messaged(sid, group):
                worker_gone_since = None
            elif worker_gone_since is None:
                worker_gone_since = time.monotonic()
            gone_for = 0.0 if worker_gone_since is None else time.monotonic() - worker_gone_since
            alerts = waited < alert_max_s and gone_for < worker_grace_s
        if not asks and not alerts:
            return 0  # timed out, nothing left to wait for, or the worker stayed gone
        if slice_end is not None and time.monotonic() >= slice_end:
            if carry is not None:
                carry["gone"] = None if worker_gone_since is None else time.time() - (time.monotonic() - worker_gone_since)
            return SLICE_OVER
        if holder[0] is None and time.monotonic() >= retry_at:
            holder[0] = ServiceWatch.open(sid)
            retry_at = time.monotonic() + retry_s
            if holder[0] is not None:
                continue  # baselined now: one look at once, then sleep on it
        watch = holder[0]
        left = float("inf") if slice_end is None else max(0.05, slice_end - time.monotonic())
        if watch is None:
            time.sleep(min(left, poll_s if asks and waited < max_s else alert_poll_s))
            continue
        pause = min(recheck_s, left)
        if asks:
            ceiling = max_s if waited < max_s else request_max_s
            pause = min(pause, ceiling - waited, _next_lapse(sid, asks) or pause)
        if alerts:
            pause = min(pause, alert_max_s - waited)
            if worker_gone_since is not None:
                pause = min(pause, worker_grace_s - (time.monotonic() - worker_gone_since))
        try:
            watch.wait(max(0.05, pause), sid)
        except (OSError, ValueError):  # ConnectionError is an OSError: the service went away
            watch.close()
            holder[0] = None
            retry_at = time.monotonic() + min(retry_s, SERVICE_LOST_RETRY_S)


def _owes_reminder(sid: str) -> bool:
    """Could the owed hook (`owed_hook.py`, the same stop's other Probe entry) send the agent back
    now? A hold's `followup_message` would replace its reminder (the harness keeps one): the hold
    stands down instead, as the reminder's own ledger counts every send."""
    try:
        marker = _hook_harness().load_sibling("_session_marker")
        return bool(marker.is_inline(sid) and marker.agent_owes(sid))
    except Exception:  # noqa: BLE001 -- unreadable: nothing owed, as the owed hook reads it
        return False


def no_wake() -> bool:
    """A harness whose Stop hook cannot hold the turn's end for a late answer:
    messages still arrive at prompts and after tool calls in the same
    `additionalContext` shape. Its wake, where it has one, is another's (D-P:
    the Probe service queues a line into an idle Codex TUI, pi's extension
    starts its own turn). From the registry row's `wake_by`, read raw: not a
    name, and no registry loader in every Stop hook."""
    harness = _hook_harness()
    return harness.current().wake_by != harness.WAKE_BY_STOP_HOOK


#: A Stop payload bigger than this is not handed over (it goes through a pipe).
HAND_OVER_MAX_BYTES = 32768


def hand_over_stop(raw: str) -> None:
    """The Stop wake runs from claude-reads.json, outside dispatch.py, straight
    from the folder the session started in. Hand it to the installed copy as
    dispatch.py hands every other event (`dispatch.installed_root`), so one
    session's waiter and its deliverers run one version: its reads_hook.py is
    exec'd with this payload on stdin. A copy whose reads_hook.py will not
    compile, or any failure before the exec: wait here."""
    try:
        import dispatch

        target = dispatch.installed_root(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), os.environ)
        if target is None:
            return
        script = os.path.join(target, "hooks", "reads_hook.py")
        with open(script, encoding="utf-8") as handle:
            compile(handle.read(), script, "exec")
        data = raw.encode("utf-8")
        if len(data) > HAND_OVER_MAX_BYTES:
            return
        env = dict(os.environ)
        env[dispatch.root_variable(env)] = target
        env[dispatch.HANDED_OVER] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        read, write = os.pipe()
        os.write(write, data)
        os.close(write)
        os.dup2(read, 0)
        os.close(read)
        # `-S` when this ran with it (a hook on Probe's own python): never the CLI's site-packages.
        os.execve(sys.executable, [sys.executable, *(["-S"] if sys.flags.no_site else []), script], env)
    except Exception:  # noqa: BLE001 -- a hook never breaks the session: wait here
        return


#: The Stop wake's own budget from claude-reads.json (its `timeout`, 604860 s), less a margin.
STOP_ENTRY_S = 604800.0


def _run_by_service() -> bool:
    """The service's run of the wake (its slice, `dispatch.run_by_service`): it waits here."""
    if os.environ.get(VIA_ENV):
        return True
    try:
        import dispatch

        return dispatch.run_by_service()
    except Exception:  # noqa: BLE001 -- a hook never breaks the session
        return False


def _forward_stop(raw: str) -> int:
    """The wake from claude-reads.json, which Claude Code runs itself: held by the Probe service
    (`_hook_forward.forward_wait`), never here (service-only task 13). Its exit status."""
    try:
        import dispatch

        client = dispatch._load_by_path("_hook_forward")
        return client.forward_wait(os.path.dirname(dispatch.HERE), raw.encode("utf-8", "surrogateescape"),
                                   until=time.monotonic() + STOP_ENTRY_S, harness=dispatch.agent_id(os.environ),
                                   root_env=dispatch.root_variable(os.environ))
    except Exception:  # noqa: BLE001 -- a hook never breaks the session
        return 0


def _yields_to_shim() -> bool:
    """The Stop wake from claude-reads.json, outside dispatch.py: it steps aside
    as dispatch.py's events do (`dispatch.yields_to_shim`, codex-capture-fixes
    D35) for an agent process the frozen hook shim answers."""
    try:
        import dispatch

        return dispatch.yields_to_shim()
    except Exception:  # noqa: BLE001 -- a hook never breaks the session: wait here
        return False


def main() -> int:
    if sys.argv[1:2] == ["--report"] and len(sys.argv) >= 4:
        # pi's idle poller showed these inbox messages (`mailbox.delivered`): Probe hears it from the
        # service's run of this hook, never from the extension's own network call.
        if not _run_by_service():
            return 0
        report_delivered(sys.argv[2], sys.argv[3:])
        return 0
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw)
    except ValueError:
        return 0
    if not isinstance(payload, dict):
        return 0
    event = payload.get("hook_event_name") or ""
    try:
        if event in ("UserPromptSubmit", "PostToolUse") and not _run_by_service():
            return 0  # a route of the dispatcher's lanes: only the Probe service runs it
        if event == "UserPromptSubmit":
            return on_prompt(payload)
        if event == "PostToolUse":
            return on_tool(payload)
        if event == "Stop":
            if _run_by_service():
                return on_stop(payload, **_slice_options(), group=_wake_group())
            if _yields_to_shim():
                return 0  # the frozen hook shim's wake runs for this process
            hand_over_stop(raw)
            if no_wake():
                return 0  # no Stop wait here: its wake is another's (Codex: the service's queued line)
            return _forward_stop(raw)
    except Exception:  # noqa: BLE001 -- a hook never breaks the session
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
