"""the closed vocabularies requests and events carry: sessions, topics, mailbox, jobs and update steps."""

from __future__ import annotations

import enum
from enum import IntEnum


class _StrEnum(str, enum.Enum):  # noqa: UP042 -- enum.StrEnum is 3.11+, the tap runs on older pythons
    """3.11's `enum.StrEnum` on any python (this file is the tap's, run by the system python)."""

    __str__ = str.__str__
    __format__ = str.__format__


#: `session.list`'s `sessions[].receipts` (plan D29; `receipts.py`): what the
#: server has taken of the session's transcript and what waits, and `scope`,
#: whose (the journal's account: RECEIPT_SCOPE_FIELDS). A reader overlays a
#: receipt only where its scope is the account it shows.
RECEIPT_FIELDS = (
    "last_line",
    "received_bytes",
    "received_at",
    "pending_bytes",
    "pending_lines",
    "pending_batch",
    "finalized",
    "retrying",
    "offline",
    "scope",
    "source_gone",
)
#: `scope`: the journal's backend (its base URL's host, `:port` when named)
#: and customer id.
RECEIPT_SCOPE_FIELDS = ("backend", "customer")
#: `session.list`'s `harnesses[]`: per agent and scope.
HARNESS_RECEIPT_FIELDS = (
    "harness",
    "scope",
    "sessions",
    "alive",
    "received_at",
    "pending_bytes",
    "pending_lines",
    "pending_batches",
)
class Cap:
    """`service.hello`'s `caps`: what this service guarantees beyond its
    methods, for a client that must not rely on it where an older service
    (same method, older code) does not. A service from before `caps` sends none."""

    #: Said by every service since `action.run` refused a caller in a sandbox;
    #: an older CLI hands a wizard action only to a service that says it. Since
    #: service-only D2 a fenced caller's action runs (outside its fence).
    ACTION_SANDBOX = "action.sandbox"
    #: `hooks.run {routes: "service"}` v1 (`service/hooks/proxy/DESIGN.md`): the
    #: service runs a frozen hook shim's events from its own copy of Probe's
    #: routes, and drains the shim's queue files. A migration to the shim checks
    #: it (and one capability call) before it removes a harness's old plugins.
    HOOKS_PROXY = "hooks.proxy.v1"
    #: `hooks.run {routes: "service", v: 2, reply: "actions"}` and `hooks.ack`: pi's extension
    #: forwards its events here and applies the actions; without it, pi runs its own code.
    HOOKS_PROXY_V2 = "hooks.proxy.v2"
    #: The v2 shim (`probe-hooks-2`) sends `wait_ms`, `budget_ms`, `cut` and acks receipts only to a
    #: service whose hello lists this (SHIM-V2 §3; `hook_shim.CAP_SHIM2`, its twin).
    HOOKS_PROXY_SHIM2 = "hooks.proxy.shim2"
    #: This service writes a Mac's own hint (`entry.write_host_key`) the v3 shim (`probe-hooks-3`) finds its folder
    #: by; a move to v3 needs it (machine-key-binding N-D11).
    HOOKS_PROXY_SHIM3 = "hooks.proxy.shim3"


    #: The service drains outbox journals with its own code (plan D8): `outbox.drain`
    #: needs no interpreter of the caller's, and `service.hello`'s `outbox_journals`
    #: lists the journal versions it reads (`wire.OUTBOX_JOURNALS`).
    OUTBOX_JOURNAL = "outbox.journal.v1"
    #: `api.call`, `files.hash` and `credentials.hold` (plan D10, D20, D21): a training
    #: process sends no HTTP and hashes nothing itself.
    SDK_RELAY = "sdk.relay.v1"
    #: The 5 SDK methods (`FENCED_SDK_METHODS`) are served to a sandboxed caller (D31, N1): said only to a
    #: hello with `drains_itself` (D-N1-4), and only while all 5 are (`policy`'s assert, D-N1-1). Decision 14.
    SDK_FENCED = "sdk_fenced"
    #: The drop folder carries `api.call` bodies and answers past 512 KiB as body files (N1-3, D-N1-13): a
    #: sandboxed SDK that reaches this service only there is served (`sdk_fenced`) only beside it.
    DROP_BODIES = "drop.bodies.v1"
    #: `api.call` with `stream: true` (the live events' SSE, rl-next W55): a held response whose
    #: body goes into a socket the caller passed, as it comes.
    SDK_RELAY_STREAM = "sdk.relay.stream.v1"
    #: `mailbox.post` keeps a message's `partial` (S1: `Message.from_dict` reads it). An older
    #: service rebuilds the post without it, so a worker posts a partial answer here only when the
    #: hello says this, and otherwise writes the file itself (R13).
    MESSAGE_PARTIAL = "message.partial"


CAPS = frozenset({
    Cap.ACTION_SANDBOX, Cap.HOOKS_PROXY, Cap.HOOKS_PROXY_V2, Cap.HOOKS_PROXY_SHIM2, Cap.HOOKS_PROXY_SHIM3,
    Cap.OUTBOX_JOURNAL, Cap.SDK_RELAY, Cap.SDK_RELAY_STREAM, Cap.MESSAGE_PARTIAL, Cap.SDK_FENCED,
    Cap.DROP_BODIES,
})
#: What a delivery service (the SDK's own, `probe.sdk.delivery.service`) serves: the SDK's parts only.
DELIVERY_CAPS = frozenset({Cap.OUTBOX_JOURNAL, Cap.SDK_RELAY, Cap.SDK_RELAY_STREAM})
#: The SDK's methods a machine service serves a fenced caller only when it says `sdk_fenced` (D31, N1): an older one
#: refuses them `sandboxed`, and the SDK process moves to a service of its own (`handoff.check_own_service_first`,
#: `handoff.request`). Here, not in `handoff`, so the service's policy reads it without loading the SDK's client door.
FENCED_SDK_METHODS = frozenset({"api.call", "files.hash", "credentials.hold", "outbox.drain", "box.watch"})
#: The first SDK that moves a sandboxed job to a Probe service of its own (12-13 PR1a); a `sandboxed` refusal of an
#: older one names the upgrade (plan anthrogen-reports-12-17 D1).
FENCED_SDK_MIN_VERSION = "0.857.0"


class ServiceRole(_StrEnum):
    """What a service runs, chosen once at its start (`python -m probe.service --role`)."""

    #: Everything: sessions, hooks, recorders, updates, keeper units (an installed CLI's).
    MACHINE = "machine"
    #: Started by the SDK where no CLI is installed (no `runtime.json`): drains, `api.call`,
    #: `files.hash`, `credentials.hold`, telemetry only. No updater, keeper, recorders or Codex trust.
    DELIVERY = "delivery"


class RelayFailure:
    """`api.call`'s `{failed: <kind>, message}`: no HTTP answer came, and why. The SDK raises
    the httpx error of the same kind, so its retries and error mapping stay as they are."""

    CONNECT = "connect"  # never reached the server: safe to resend
    TIMEOUT = "timeout"  # sent, no answer in time
    PROTOCOL = "protocol"  # the answer broke off
    #: Never sent: the caller's deadline passed while it waited for a thread (M3).
    EXPIRED = "expired"
    #: Never sent: a caller in a sandbox named an address it may not reach (plan D25).
    REFUSED = "refused"
    #: The body passed `max_bytes`, or was too big for the answer with no `body_sink`.
    TOO_LARGE = "too_large"
    OTHER = "other"


RELAY_FAILURES = frozenset({
    RelayFailure.CONNECT, RelayFailure.TIMEOUT, RelayFailure.PROTOCOL, RelayFailure.EXPIRED, RelayFailure.REFUSED,
    RelayFailure.TOO_LARGE, RelayFailure.OTHER,
})


class NotesMode:
    """`notes.sync`'s `mode`: the two `probe notes sync`s the hooks run."""

    #: `probe notes sync --push-only`: a turn's edits out, no pull (Stop).
    PUSH = "push"
    #: `probe notes sync`: fetch, merge, push, and re-render the instruction
    #: files' block (a session's start and end).
    RECONCILE = "reconcile"


NOTES_MODES = frozenset({NotesMode.PUSH, NotesMode.RECONCILE})


class JobOutcome:
    """`notes.sync`'s `outcome`."""

    #: A run starts once the debounce has passed (requests meanwhile join it).
    SCHEDULED = "scheduled"
    #: One runs now: this request joins the one run right after it.
    QUEUED = "queued"


class Action:
    """`action.run`'s `action`: the `python -m probe.core.run` actions that
    change the device (`probe.core.requests.ActionName`, its reads excepted).
    Every one of them is mutating, so they run one at a time."""

    CONFIGURE = "configure"
    RECORDER = "recorder"
    LOGOUT = "logout"
    UPDATE = "update"
    #: `{"workspace": <id|slug|name> | null, "team_items": "show"|"hide"}`: limit what
    #: Probe on this computer reads to one workspace (null: the whole team). Its
    #: `result` row's `actual` is `probe workspace limit --json`'s object.
    WORKSPACE_LIMIT = "workspace_limit"
    #: `{"state": "on"|"off", "agents": [<agent>] | null}`: session transcripts on or
    #: off (`probe capture`); a `result` row per agent, `actual` its `transcript_state`.
    CAPTURE = "capture"


ACTIONS = frozenset(
    {
        Action.CONFIGURE,
        Action.RECORDER,
        Action.LOGOUT,
        Action.UPDATE,
        Action.WORKSPACE_LIMIT,
        Action.CAPTURE,
    }
)


class ActionState:
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"


class CheckTrigger:
    """What asked for an update cycle (`update.check_now`'s `trigger`, and what
    the updater records)."""

    CLI = "cli"  # the CLI on its own: the every-command check, a run's end
    SESSION = "session"  # a coding agent's session start (the plugin hook, pi)
    SCHEDULE = "schedule"  # the service's own 6-hourly check
    #: The lifeboat, from the keeper unit, when no check ran for 6 h: a machine
    #: with no session (and so no service) is still checked (plan fool-proof-updates B2).
    KEEPER = "keeper"
    #: The service saw every Codex close while Codex's plugin update waited for that (`agent_close.py`).
    AGENT_CLOSED = "agent_closed"


CHECK_TRIGGERS = frozenset(
    {
        CheckTrigger.CLI,
        CheckTrigger.SESSION,
        CheckTrigger.SCHEDULE,
        CheckTrigger.KEEPER,
        CheckTrigger.AGENT_CLOSED,
    }
)
#: The triggers only the service starts, in its own process (`agent_close.py`): `update.check_now` refuses them
#: from a client, so none can start a cycle with no cooldown.
SERVICE_CHECK_TRIGGERS = frozenset({CheckTrigger.AGENT_CLOSED})


class ReportTrigger:
    """The server's update-report words (`app/client_version/
    update_report_router.py` `UpdateTrigger`): what an update child reports
    under (`PROBE_AUTOUPDATE_TRIGGER`), so the report lands under a trigger the
    server knows. `action.run`'s `trigger` takes these."""

    SESSION_START = "session_start"
    CLI = "cli"
    MANUAL = "manual"
    AGENT_CLOSED = "agent_closed"


REPORT_TRIGGERS = frozenset(
    {ReportTrigger.SESSION_START, ReportTrigger.CLI, ReportTrigger.MANUAL, ReportTrigger.AGENT_CLOSED}
)

#: A cycle's trigger as the server's report names it, until the server learns
#: `schedule` and `keeper`: both automatic and tied to no agent session.
REPORT_FOR_CHECK = {
    CheckTrigger.CLI: ReportTrigger.CLI,
    CheckTrigger.SESSION: ReportTrigger.SESSION_START,
    CheckTrigger.SCHEDULE: ReportTrigger.CLI,
    CheckTrigger.KEEPER: ReportTrigger.CLI,
    CheckTrigger.AGENT_CLOSED: ReportTrigger.AGENT_CLOSED,
}


class CheckOutcome:
    """`update.check_now`'s `outcome`; `manifest.refresh` answers with the
    first three (`started`, `running`, `recent`)."""

    STARTED = "started"  # a cycle starts now
    SCHEDULED = "scheduled"  # not yet (discovering, an agent closing, the hook moves' child): starts when that ends
    RUNNING = "running"  # a cycle is already running
    RECENT = "recent"  # a cycle finished less than the cooldown ago
    DEFERRED = "deferred"  # not now: `reason` says why (DeferReason)


class DeferReason:
    """Why an update cycle did not apply anything (`update.deferred`)."""

    AUTO_UPDATE_OFF = "auto_update_off"
    #: A Probe daemon worker held its session lock. Sent by no service since
    #: vespper U-D6 (workers are stopped, never waited for); kept because API v1 only grows.
    DAEMON_RECORDING = "daemon_recording"
    #: A training run holds a run lock (`<state>/runs/`).
    RUN_IN_FLIGHT = "run_in_flight"
    #: A terminal `probe wizard` (or the update child's own lock) holds `wizard.lock`.
    SETUP_RUNNING = "setup_running"
    #: An `action.run` of this service is running.
    ACTION_RUNNING = "action_running"
    #: A volume the CLI install writes has too little free space (T21: `cli_install.failed_step = disk`).
    LOW_DISK = "low_disk"
    #: The hook moves' old copies' cleanup child still runs from the installed files (a moment, rarely more).
    HOOK_CLEANUP = "hook_cleanup"
    #: Sent by no service since Windows went (service-only D16); kept because API v1 only grows.
    UNSUPPORTED = "unsupported"


class UpdateStep:
    """An update cycle's steps, in order (plan D3, X1, R2)."""

    #: `python -m probe.core.run update`: the CLI's uv tool env (CLI, daemon,
    #: SDK) and every coding agent's plugins and pi's package, in one run.
    CLI_AND_PLUGINS = "cli_and_plugins"
    #: The service's own code: a new CLI version means a restart.
    SELF = "self"


class StepState:
    STARTED = "started"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"
    DEFERRED = "deferred"


class StopReason:
    """`service.stopping`'s `reason`."""

    IDLE = "idle"
    STOP = "stop"
    SIGNAL = "signal"
    #: An update cycle installed a new CLI: the next `ensure` starts its code.
    UPDATE = "update"
    #: A session asked to be recorded by a newer tap than the one loaded (plan A2).
    TAP_UPDATE = "tap_update"
    #: Probe refused this machine's login for good: no service starts for background work until a sign-in (T6).
    RETIRED = "retired"


class BackgroundState:
    """`outbox.drain` / `box.watch`'s `state` when `accepted`."""

    STARTED = "started"  # a child starts now
    RUNNING = "running"  # this service's child for it runs already


class StallCause:
    """Why a drain the service started has not begun sending (G1b): `outbox.drain`'s `stuck.cause`, the
    `background` report's `facts.cause` and `service.status`'s `background.stuck.cause`."""

    HOME_FROZEN = "home_frozen"  # the folder its code loads from did not answer: it waits for the home
    START_HUNG = "start_hung"  # that folder answers: its start hangs on something else


class DrainEnded(_StrEnum):
    """How a stuck drain stopped being stuck (G1b): the `background` recovery report's `facts.ended` (the server's
    `app/ops/diagnostics/notify.py` `DrainEnded`)."""

    TOOK_LEASE = "took_lease"  # it began sending
    EXITED = "exited"  # the stuck one ended (or its waiting start's fork failed)
    STARTED = "started"  # its start waited on its interpreter, and only its fork returned


#: `outbox.drain`'s answer field, present while a drain of that folder is stuck: `{cause, since}` (epoch s).
STUCK_FIELD = "stuck"


class BackgroundRefusal:
    """`{accepted: false, reason}`: nothing started; the journal waits for the next ask."""

    SANDBOXED = "sandboxed"  # an older service's refusal of a fenced caller (outbox.drain and box.watch are served now)
    #: Nothing started by this answer (at its limits, the lease blocked by a paused check, no thread for its start, or
    #: a check not done in time): the next ask tries again.
    BUSY = "busy"
    FAILING = "failing"  # a child for it exited at its start lately
    STOPPING = "stopping"  # this service is on its way out
    UNUSABLE = "unusable"  # the folder or interpreter named is not this user's to run
    UNKNOWN_ENDPOINT = "unknown_endpoint"  # PROBE_BASE_URL not an endpoint the config names (D10)
    #: Not a failure: a sandboxed SDK sends its own queue from a thread of its own, through this service's relay
    #: (N1, D-N1-10). The machine service reads and starts nothing for a sandbox's folder.
    IN_PROCESS = "drain_in_process"


BACKGROUND_REFUSALS = frozenset(
    {
        BackgroundRefusal.SANDBOXED,
        BackgroundRefusal.BUSY,
        BackgroundRefusal.FAILING,
        BackgroundRefusal.STOPPING,
        BackgroundRefusal.UNUSABLE,
        BackgroundRefusal.UNKNOWN_ENDPOINT,
        BackgroundRefusal.IN_PROCESS,
    }
)


class Client:
    TAP = "tap"
    PI = "pi"  # harness-literal-ok: an API v1 client kind (the contract), not a harness lookup
    CLI = "cli"
    #: A training process's SDK handing off its background work (plan Q5).
    SDK = "sdk"
    #: A frozen hook shim handing over a harness's hook event (`hooks.run {routes: "service"}`).
    HOOK = "hook"


CLIENTS = frozenset({Client.TAP, Client.PI, Client.CLI, Client.SDK, Client.HOOK})


class Mode:
    DAEMON = "daemon"
    INLINE = "inline"
    OFF = "off"


MODES = frozenset({Mode.DAEMON, Mode.INLINE, Mode.OFF})


class State:
    DISCOVERING = "discovering"
    RUNNING = "running"
    GRACE = "grace"


class WorkerState:
    """`service.status` `workers[].state`: a recorded session's daemon worker,
    as the service's own supervisor sees it (`probe.service.sessions.workers`)."""

    RUNNING = "running"
    #: Being started, on a thread of its own (the interpreter's stat, the exec).
    STARTING = "starting"
    #: The switch does not want a worker (`off`, `inline`, read-only outside a
    #: daemon-profile session).
    IDLE = "idle"
    #: Another live worker holds the session's lock: asked to hand over, and
    #: none is started until it lets go.
    WAITING_FOR_LOCK = "waiting_for_lock"
    #: Not before `retry_in`: after a crash (doubling), a switch exit, missing
    #: AI libraries, or the respawn cap.
    BACKOFF = "backoff"
    #: The updater holds new worker starts (`barrier.hold_workers`, the barrier).
    HELD_FOR_UPDATE = "held_for_update"
    #: The worker said respawning cannot help (no key, a newer store, no CLI):
    #: none again until the switch moves (`gave_up_in`).
    GAVE_UP = "gave_up"
    #: Its session ended: asked to stop (SIGTERM), finishing its queue.
    DRAINING = "draining"


class Topic:
    SESSION_STARTED = "session.started"
    SESSION_ENDED = "session.ended"
    ACTION_EVENT = "action.event"
    ACTION_DONE = "action.done"
    UPDATE_STARTED = "update.started"
    UPDATE_STEP = "update.step"
    UPDATE_DONE = "update.done"
    UPDATE_DEFERRED = "update.deferred"
    SERVICE_STOPPING = "service.stopping"
    #: A watched session's reads mailbox changed (plan Q2): `{sid, parts}`,
    #: each part a MailboxPart. Only "look again": the files say what changed.
    MAILBOX_CHANGED = "mailbox.changed"
    #: A held question of a watched session was filed, rewritten, answered or
    #: removed on the approvals board (plan Q2): `{sid, ids}`.
    APPROVALS_CHANGED = "approvals.changed"


#: Every topic API v1 names. A subscription may name any of them.
TOPICS = frozenset(
    {
        Topic.SESSION_STARTED,
        Topic.SESSION_ENDED,
        Topic.ACTION_EVENT,
        Topic.ACTION_DONE,
        Topic.UPDATE_STARTED,
        Topic.UPDATE_STEP,
        Topic.UPDATE_DONE,
        Topic.UPDATE_DEFERRED,
        Topic.SERVICE_STOPPING,
        Topic.MAILBOX_CHANGED,
        Topic.APPROVALS_CHANGED,
    }
)

#: The topics whose events are about one session: `events.subscribe`'s
#: `sessions` (and `state_dir`) name which ones the service watches for the
#: connection. A subscription to one of them that names no session watches
#: every live registered session.
SESSION_TOPICS = frozenset({Topic.MAILBOX_CHANGED, Topic.APPROVALS_CHANGED})
#: `events.subscribe`'s `sessions` names at most this many.
MAX_SUBSCRIBE_SESSIONS = 64


class MailboxPart:
    """What changed in a session's reads mailbox (`<state>/reads/`), as a
    `mailbox.changed` event names it."""

    MESSAGES = "messages"  # messages/<sid>/: a message arrived, or was claimed out
    CLAIMED = "claimed"  # claimed/<sid>/: a deliverer took one
    ASKS = "asks"  # asks/<sid>/: an ask filed, or taken by the worker
    REQUESTS = "requests"  # requests/<sid>/: a request to the writer, likewise
    TURN = "turn"  # turns/<sid>: a new prompt started a turn
    WAITER = "waiter"  # turns/<sid>.waiter: a newer Stop waiter took over
    STATUS = "status"  # status/<sid>.json: the reader's health


MAILBOX_PARTS = frozenset(
    {
        MailboxPart.MESSAGES,
        MailboxPart.CLAIMED,
        MailboxPart.ASKS,
        MailboxPart.REQUESTS,
        MailboxPart.TURN,
        MailboxPart.WAITER,
        MailboxPart.STATUS,
    }
)


class EndReason:
    """Why a session left the registry (`session.ended` `reason`)."""

    END = "end"  # session.end from its registrant
    OWNER_EXIT = "owner_exit"  # its owner process exited
    EXPIRED = "expired"  # a heartbeat-only owner went quiet past the TTL


class RefusedReason:
    STALE_GENERATION = "stale_generation"
    STATUS_UNAVAILABLE = "status_unavailable"
    #: A bug in the service answering one request; the service keeps serving.
    INTERNAL = "internal"
    #: `action.cancel` of an action that is not waiting for a browser approval:
    #: it may be writing, and stopping it there could leave a half-written file.
    WRITING = "writing"
    #: `action.cancel` of an action that already finished.
    FINISHED = "finished"
    #: `service.stop` while an update step or an action runs.
    UPDATING = "updating"
    ACTION_RUNNING = "action_running"
    #: `action.run` from inside a coding agent's session the Probe daemon
    #: records (its caller's process ancestry or environment says so, plan D9).
    DAEMON_SESSION = "daemon_session"
    #: Any method that runs or stores work (the service's `Policy.WORK`) on a
    #: connection whose opener has exited (plan D9).
    CALLER_GONE = "caller_gone"
    #: A WORK method this service does not serve to a caller it cannot rule out
    #: being in a sandbox (the service's `policy.FENCED_WORK` lists those it does,
    #: service-only D2); an older service refused every WORK method so.
    SANDBOXED = "sandboxed"
    #: `service.stop` while other `probe` commands run (`cli.run`): stopping would end them.
    COMMANDS_RUNNING = "commands_running"
    #: `cli.run` while Probe is being uninstalled (the uninstall barrier is up).
    UNINSTALLING = "uninstalling"
    #: A method this service's role does not run (a `delivery` service, plan T35).
    ROLE = "role"
    #: Work beside a person's commands while Probe refuses this machine's login for good (T6).
    RETIRED = "retired"


class BusyHolder:
    """`busy`'s `data.holder.kind`: what holds the one mutating slot."""

    ACTION = "action"
    UPDATE = "update"
    #: The hook moves an update restarted onto, alone in a child (`updater/hook_moves.py`): a person's Update
    #: queues behind them, never "busy".
    HOOK_MOVES = "hook_moves"


class ShimExit(IntEnum):
    """The `probe` shim's own exit statuses (service-only T39); any other is its command's."""

    OK = 0
    #: No service answered, even after `ensure` (sysexits EX_UNAVAILABLE).
    UNAVAILABLE = 69
    #: The service went away while the command ran (EX_SOFTWARE).
    SERVICE_LOST = 70
    #: An update kept the command from starting (EX_TEMPFAIL, as the update barrier's busy).
    UPDATING = 75


class ShimReason:
    """What the shim's own exits say under `--json` (`{"ok": false, "reason"}`, plan D71): the
    words `probe.core.events.AgentInstallReason` has for them."""

    UPDATING = "updating"
    NO_SERVICE = "no_service"
    SERVICE_LOST = "service_lost"

    BY_EXIT = {ShimExit.UPDATING: UPDATING, ShimExit.UNAVAILABLE: NO_SERVICE, ShimExit.SERVICE_LOST: SERVICE_LOST}


class CommandStdio:
    """`cli.run`'s `stdio`: the caller's own fds (a terminal, pipes), or output captured into the answer."""

    FDS = "fds"
    CAPTURE = "capture"


COMMAND_STDIOS = frozenset({CommandStdio.FDS, CommandStdio.CAPTURE})
