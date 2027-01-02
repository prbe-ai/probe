#!/usr/bin/env python3
"""Probe plugin telemetry: the session funnel, observed from hooks.

One event per funnel step, so drop-off says which fix is needed
(distribution, prompting, or a bug):

    plugin.session_started   SessionStart: plugin installed & running
    plugin.mcp_used          first probe-research MCP tool call this session
    plugin.skill_invoked     a research-tracking skill fired (which one)
    plugin.probe_write       a `probe` CLI write ran (entity, verb)
    plugin.session_summary   SessionEnd: the whole funnel as booleans

Contract (mirrors version_check.py, but stricter — this hook has no user-visible
output at all):
  * OBSERVABILITY ONLY. Never gates, never blocks, never prints hook JSON that
    could alter the session. Any failure exits 0 silently.
  * NO NETWORK on the hook path. The observing process parses stdin, updates a
    tiny state file, and hands the event to a DETACHED sender
    (start_new_session) which does the enrichment (identity, versions) and hands
    the batch to the Probe service (`telemetry.send`), which posts it from a
    thread of its own (service-only plan, task 14: nothing here posts to
    PostHog). A PostHog outage costs the session nothing.
  * METADATA ONLY. Event properties are ids, versions, whitelisted skill/entity/
    verb names and booleans. No prompts, no commands, no paths, no contents.
  * KILLSWITCH. PROBE_TELEMETRY=off (or 0/false/no/disabled) disables everything.
  * HOSTED ONLY. The sender no-ops when the configured base_url is not the
    hosted service — self-host machines never call the vendor (the client-side
    extension of tests/selfhost/test_egress.py's promise).
  * STDLIB ONLY. Runs under the system python3; `probe` and `posthog` are not
    importable here and never will be (see test_plugin_telemetry.py). The
    shared contract (key, host, killswitch, identity, batch shape) lives in
    the VENDORED `_telemetry_core.py` beside this file — a byte-identical copy
    of src/probe/analytics/core.py, refreshed by `make sync-telemetry-core`
    and pinned by tests/test_telemetry_core_parity.py. Never edit the copy.

Identity: distinct_id is the Probe user's UUID (GET /v1/me, cached 24h, resolved
only in the detached sender), the same value app/core/analytics.py and the
dashboard identify with, so plugin events merge with server and browser events.
Unauthenticated machines fall back to a stable per-machine id with
$process_person_profile off (the backend's convention for non-person actors) so
the "installed but never logged in" population stays countable without minting
fake person profiles. The machine id also rides every event as a plain property
(the cross-surface join key — see _telemetry_core.machine_id). The team group
key is the tenant slug (customer_id), matching analytics.capture(); it is
OMITTED when unknown, never null.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time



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

def _load_core():
    """The vendored contract module, loaded by EXPLICIT sibling path only.

    Never a bare `import _telemetry_core`: sys.path can carry the user's
    project (session env), and executing a same-named stranger module inside
    a hook would be arbitrary code execution — fail closed instead. Works
    under every real loading mode: script run (`python3 telemetry.py …`, how
    hooks and the detached sender execute) and the test suite's
    spec_from_file_location (no package, no path entry).
    """
    import importlib.util  # noqa: PLC0415

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_telemetry_core.py")
    spec = importlib.util.spec_from_file_location("_telemetry_core", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


try:
    _core = _load_core()
except BaseException:  # noqa: BLE001 - a hook contracted to silence must not
    # traceback at import time: hooks.json execs this file with NO stderr
    # redirect, so a missing/corrupt/quarantined sibling (plugin-update window,
    # AV quarantine) would otherwise print + exit 1 on EVERY tool call.
    sys.exit(0)

POSTHOG_HOST = _core.POSTHOG_HOST
POSTHOG_KEY = _core.POSTHOG_KEY
SEND_TIMEOUT = _core.SEND_TIMEOUT
ME_CACHE_TTL = _core.ME_CACHE_TTL
DEFAULT_BASE = _core.DEFAULT_BASE
STATE_DIR = "/tmp/probe-telemetry"  # per-session funnel flags; pruned after 2 days

#: A queued event's id and when it happened (the Probe service sets both, `queue.EVENT_ID_ENV`): its
#: events go out under uuid5 ids, stored in the session's state with the count change they come with,
#: so a retry sends the same rows (PostHog keeps one per uuid) and counts nothing twice (T24).
HOOK_EVENT_ID_ENV = "PROBE_HOOK_EVENT_ID"
HOOK_EVENT_AT_ENV = "PROBE_HOOK_EVENT_AT"
EFFECTS_KEY = "effects"
ENDED_KEY = "ended_by"
#: Effects kept per session: past the queue's 128 waiting events, so none is dropped before its retry.
MAX_EFFECTS = 256
EFFECT_NAMESPACE = "6f1d4f3e-7c51-4d0e-9a57-3b1f0c2e8d41"

#: The `surface` every plugin event carries: one value of the closed list in
#: contracts/probe_contracts/analytics/surfaces.json (pinned by test_contracts_analytics.py).
SURFACE = "plugin"

EVENT_SESSION_STARTED = "plugin.session_started"
EVENT_MCP_USED = "plugin.mcp_used"
EVENT_SKILL_INVOKED = "plugin.skill_invoked"
EVENT_WRITE = "plugin.probe_write"
EVENT_SESSION_SUMMARY = "plugin.session_summary"

# Our skills, by slug. Skill invocations arrive as "track-work" or namespaced
# "probe-research:track-work"; match the trailing slug. The pre-consolidation
# names stay listed forever: a resumed transcript can invoke one against this
# newer hook file, and an unlisted slug silently stops counting.
RESEARCH_SKILLS = {
    "probe",
    "track-work",
    "visualize-progress",
    "instrument-code",
    "audit-team-note",
    "edit-notes",
    "plan-research-review",
    "write-summary",
    "overview-visuals",
    # the page skills a full-page summary is written by (ARTIFACT-PAGES P2)
    "overview-page",
    "overview-contract",
    "overview-charts",
    "artifact-diagramming",
    "probe-design",
    # a pane: the agent's own visual on a project or experiment (run compare + panes T12)
    "write-pane",
    # fix, update, settings, past work, account or uninstall, by asking (install-one-go D21)
    "manage-probe",
    # connect a team's GPU machines or cluster; every profile's since compute opened to every team (11-27)
    "compute-setup",
    # read an RL run's episodes, rollouts, branches and turns (rl-agent-reads, 11-30)
    "inspect-rl-runs",
    "probe-setup",
    "probe-research-setup",  # the setup command's name before the rename to Probe
    # retired names (kept for resumed transcripts and cached installs);
    # notes-audit and pull-rules were renamed on 2026-09-17
    "artifact-design",
    "notes-audit",
    "pull-rules",
    "start-research-work",
    "track-research-work",
    "toggle-research-tracking",
    "research-tracking",
    "instrument-training-runs",
    "capture-run-inputs",
    "show-research-timeline",
    # removed skills, same reason: a cached plugin install still has them
    "write-overview",
    "set-rule",
    "read-rules",
    "write-preview",  # removed with project previews (delete-all-panes T5)
}

#: The old names' loose match (main's), kept beside the exact prefixes (`is_probe_mcp_tool`).
MCP_TOOL_RE = re.compile(r"^mcp__.*probe[-_]research")


def is_probe_mcp_tool(tool_name: str) -> bool:
    """A Probe MCP tool, under either install name: exact prefixes (`install_names.json`), never another
    product's `mcp__probe_x__`; the bare new key (`mcp__probe__`) only where the agent names MCP by key."""
    if MCP_TOOL_RE.match(tool_name):
        return True
    try:
        names = _load_install_names().get_install_names()
    except Exception:  # noqa: BLE001
        return False
    if names.is_probe_mcp_tool(tool_name):
        return True
    if not names.is_probe_mcp_tool(tool_name, is_bare_key=True):
        return False  # only a bare-key name (`mcp__probe__x`) reads Codex's config.toml
    try:
        harness = _hook_harness()
        return harness.current().mcp == "config-toml" and harness.is_mcp_key_ours(names.new)
    except Exception:  # noqa: BLE001
        return False


def _load_install_names():
    """The install names beside this file (`_install_names.py`)."""
    return _load_sibling("_install_names")


def _load_sibling(name: str):
    """A file beside this one, loaded by explicit path."""
    import importlib.util  # noqa: PLC0415

    key = f"_probe_hooks.{name}"
    if key in sys.modules:
        return sys.modules[key]
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name + ".py")
    spec = importlib.util.spec_from_file_location(key, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[key] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(key, None)
        raise
    return module

# `probe <entity> <verb>` pairs that mutate research state. Reads (get, show,
# list, status, check, download, versions) are deliberately not events — the
# funnel question is "did anything get RECORDED", not "was probe touched".
PROBE_ENTITIES = {
    "project",
    "experiment",
    "run",
    "runs",
    "note",
    "notes",
    "artifact",
    "span",
    "group",
    "version",
    "views",
    "view",
    "outbox",
}
WRITE_VERBS = {
    "create",
    "set",
    "use",
    "start",
    "end",
    "tag",
    "child",
    "write",
    "append",
    "add",
    "version-add",
    "pin-impact",
    "upload",
    "freeze",
    "unfreeze",
    "retry",
}
# `run group create` and `metrics view create` count as their subgroup's (`group`, `view`).
PROBE_CMD_RE = re.compile(
    r"(?:^|[;&|(\s])probe\s+(?:run\s+(?=group\s)|metrics\s+(?=view\s))?([a-z][a-z-]*)\s+([a-z][a-z-]*)"
)

# Cap per-session write events: a shell loop logging metrics via the CLI must
# not turn telemetry into the noisiest thing in the project. The summary event
# still carries the true count.
MAX_WRITE_EVENTS = 20


def telemetry_disabled() -> bool:
    return _core.telemetry_disabled()


# ---------------------------------------------------------------------------
# Config / identity — thin wrappers over the vendored core (kept as module
# functions so existing callers and tests keep their seams)
# ---------------------------------------------------------------------------


def read_cli_config() -> dict:
    return _core.read_cli_config()


def machine_id() -> str:
    return _core.machine_id()


def _tap_customer_id() -> str | None:
    """Tenant slug from the tap's pairing state, read-only — the zero-network
    fallback for the team group when /v1/me is unreachable. Only present when
    the transcript tap is paired; None is a normal answer."""
    try:
        import sqlite3

        # THIS harness's tap folder (it used to read Claude Code's for every one).
        capture = _hook_harness().current().capture
        if capture is None:
            return None
        db = os.path.join(str(capture.state_dir()), "state.db")
        if not os.path.exists(db):
            return None
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=1)
        try:
            row = conn.execute("SELECT v FROM meta WHERE k = 'customer_id'").fetchone()
        finally:
            conn.close()
        return row[0] if row and row[0] else None
    except Exception:
        return None


def resolve_identity(cfg: dict) -> dict:
    """See _telemetry_core.resolve_identity; the tap's tenant slug is the
    plugin-specific zero-network fallback for the team group."""
    try:
        context = _load_sibling("_host_backoff").make_server_context()
    except Exception:  # noqa: BLE001 -- urllib's own trust, as where no server has a CA of its own
        context = None
    return _core.resolve_identity(cfg, fallback_customer_id=_tap_customer_id(), context=context)


def plugin_version() -> str | None:
    path = os.environ.get("PROBE_PLUGIN_JSON")
    if not path:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        plugin = _hook_harness().current().plugin or {}
        flavor = plugin.get("manifest_dir") or ".claude-plugin"
        path = os.path.join(root, flavor, "plugin.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f).get("version")
    except Exception:
        return None


def cli_version() -> str | None:
    probe_bin = os.environ.get("PROBE_BIN") or "probe"
    try:
        out = subprocess.run(
            [probe_bin, "--version"], capture_output=True, text=True, timeout=SEND_TIMEOUT
        )
        if out.returncode == 0:
            v = (out.stdout or "").strip()
            return v.split()[-1] if v else None
    except Exception:
        return None
    return None


# ---------------------------------------------------------------------------
# Per-session funnel state
# ---------------------------------------------------------------------------


def _state_path(session_id: str) -> str:
    # session ids are Claude/Codex-issued UUIDs; sanitize anyway before using
    # one as a filename.
    safe = re.sub(r"[^0-9a-zA-Z-]", "", session_id)[:64]
    return os.path.join(STATE_DIR, f"{safe}.json")


def load_state(session_id: str) -> dict:
    try:
        with open(_state_path(session_id), encoding="utf-8") as f:
            state = json.load(f)
        if isinstance(state, dict) and ENDED_KEY not in state:
            return state
    except Exception:
        state = None
    fresh = {"started_at": time.time(), "mcp_used": False, "skills": [], "writes": 0}
    if isinstance(state, dict) and isinstance(state.get(EFFECTS_KEY), dict):
        fresh[EFFECTS_KEY] = state[EFFECTS_KEY]  # an ended session's: a retry of its end sends them again
    return fresh


def get_effect_id() -> str | None:
    """The queued event this run is (HOOK_EVENT_ID_ENV), or None: a live event, its effects not kept."""
    value = os.environ.get(HOOK_EVENT_ID_ENV, "")
    return value if 8 <= len(value) <= 64 and value.isalnum() else None


def get_kept_effect(state: dict, effect: str | None) -> list | None:
    """The events an earlier attempt of `effect` stored (its count change already in `state`)."""
    kept = (state.get(EFFECTS_KEY) or {}).get(effect) if effect else None
    return kept if isinstance(kept, list) else None


def keep_effect(state: dict, effect: str, events: list[dict]) -> list[dict]:
    """`events` with stable ids (uuid5 of the effect and its index) and the event's own time, stored in
    `state` beside its count change (one `save_state` writes both). The oldest go past MAX_EFFECTS."""
    import uuid  # noqa: PLC0415
    from datetime import datetime, timezone  # noqa: PLC0415

    try:
        at = float(os.environ.get(HOOK_EVENT_AT_ENV) or time.time())
        stamp = datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, OverflowError, OSError):  # not a time a clock can show: now's
        stamp = datetime.fromtimestamp(time.time(), timezone.utc).isoformat().replace("+00:00", "Z")
    namespace = uuid.UUID(EFFECT_NAMESPACE)
    stamped = [{**event, "uuid": str(uuid.uuid5(namespace, f"{effect}:{index}")), "timestamp": stamp}
               for index, event in enumerate(events)]
    effects = state.get(EFFECTS_KEY) if isinstance(state.get(EFFECTS_KEY), dict) else {}
    effects[effect] = stamped
    while len(effects) > MAX_EFFECTS:
        effects.pop(next(iter(effects)))
    state[EFFECTS_KEY] = effects
    return stamped


def save_state(session_id: str, state: dict) -> None:
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp = _state_path(session_id) + f".{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f)
        os.replace(tmp, _state_path(session_id))
    except Exception:
        pass


def prune_state(max_age_days: float = 2.0) -> None:
    """Drop state for sessions that never reached SessionEnd (crash, kill).

    os.scandir, not find(1): `find /tmp` on macOS matches the /tmp symlink
    itself and silently descends into nothing (see the tap hook's war story).
    """
    try:
        cutoff = time.time() - max_age_days * 86400
        with os.scandir(STATE_DIR) as it:
            for entry in it:
                try:
                    if entry.is_file() and entry.stat().st_mtime < cutoff:
                        os.unlink(entry.path)
                except Exception:
                    continue
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def _match_root_skill(name: str) -> str | None:
    """Only count a collision alias when Probe installed it. Leave the person's own skill out."""
    harness = _hook_harness()
    row = harness.current()
    known = name if name in RESEARCH_SKILLS else None
    if not row.can("root_skills"):
        return known
    core = harness.load_sibling("_root_skills_core")
    slug = name.removeprefix(core.COLLISION_PREFIX)
    if not known and slug not in RESEARCH_SKILLS:
        return None
    home = row.home_dir()
    if home is None:
        return known
    folder = home / "skills" / name
    if core.is_ours(folder):
        return known or slug
    return None if folder.exists() else known


def match_skill(tool_name: str, tool_input: dict) -> str | None:
    """The research skill slug this tool call invokes, if any."""
    candidates: list[str] = []
    if tool_name in ("Skill", "SlashCommand"):
        for field in ("skill", "command", "skill_name", "name"):
            v = tool_input.get(field)
            if isinstance(v, str):
                candidates.append(v)
    for cand in candidates:
        words = cand.strip().lstrip("/").split()
        if not words:
            continue
        _, namespace, slug = words[0].rpartition(":")
        if not namespace:
            slug = _match_root_skill(slug)
        if slug in RESEARCH_SKILLS:
            return slug
    return None


def match_probe_writes(command: str) -> list[tuple[str, str]]:
    """(entity, verb) for every probe CLI *write* in a shell command string.

    The regex sees through chains (&&, ;, |) but not through quoting or
    variable indirection — telemetry, not a shell parser. Misses under-count;
    they never invent a write that did not happen.
    """
    writes = []
    for entity, verb in PROBE_CMD_RE.findall(command or ""):
        if entity in PROBE_ENTITIES and verb in WRITE_VERBS:
            writes.append((entity, verb))
    return writes


# ---------------------------------------------------------------------------
# Emission
# ---------------------------------------------------------------------------


def spawn_sender(events: list[dict]) -> None:
    """Hand events to a detached copy of this script; return immediately.

    start_new_session detaches it from the hook's process group (the tap
    daemon's lesson: anything less dies with the hook). The payload rides
    stdin — small enough to fit a pipe buffer, invisible to `ps`.
    """
    if not events:
        return
    try:
        proc = subprocess.Popen(  # noqa: S603 - sys.executable + own file
            # `-S` when this ran with it (a hook on Probe's own python): never the CLI's site-packages.
            [sys.executable, *(["-S"] if sys.flags.no_site else []), os.path.abspath(__file__), "send"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        proc.stdin.write(json.dumps(events).encode())
        proc.stdin.close()
    except Exception:
        pass


def build_batch(events: list[dict], ident: dict, pv: str | None, cv: str | None) -> list[dict]:
    """Enrich observed events into PostHog batch entries — via the shared core,
    so property names can never drift from the CLI's `wizard.*`/`backfill.*`
    events or app/core/analytics.py. Every event says it came through the plugin (`surface`)."""
    batch = _core.build_batch(
        [{**event, "properties": {**(event.get("properties") or {}), "surface": SURFACE}} for event in events],
        ident,
        client_kind="plugin",
        lib="probe-plugin",
        client_version=pv,
        cli_version=cv,
        machine=_core.machine_id(),
    )
    for entry, event in zip(batch, events):
        if isinstance(event.get("uuid"), str):
            entry["uuid"] = event["uuid"]  # PostHog keeps one row per uuid: a retried event's rows once
    return batch


def send_from_stdin() -> None:
    """Detached sender: enrich with identity + versions, hand to the service, fail silent."""
    events = json.load(sys.stdin)
    if not isinstance(events, list) or not events:
        return
    cfg = read_cli_config()
    # Hosted-only gate: a self-host base_url means the client never calls the
    # vendor. effective_base_url honors PROBE_BASE_URL like sdk resolve() —
    # a self-hoster configured through env must be muted too. Checked here,
    # off the hook path, where the config is read anyway.
    if not _core.hosted_base_url(_core.get_telemetry_base_url(cfg)):
        return
    ident = resolve_identity(cfg)
    pv = plugin_version()
    # `probe --version` costs a subprocess; pay it only on the two per-session
    # events where a stale CLI is the question being asked.
    enrich_cli = any(
        e.get("event") in (EVENT_SESSION_STARTED, EVENT_SESSION_SUMMARY) for e in events
    )
    cv = cli_version() if enrich_cli else None
    send_batch(build_batch(events, ident, pv, cv))


def send_batch(entries: list[dict]) -> None:
    """The batch to the Probe service (`telemetry.send`), which posts it; dropped when none
    takes it (observability never becomes observable)."""
    import importlib.util  # noqa: PLC0415

    key = "_probe_hooks._service_call"
    module = sys.modules.get(key)
    if module is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_service_call.py")
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        spec.loader.exec_module(module)
    module.call("telemetry.send", {"entries": entries[:256]})  # MAX_TELEMETRY_ENTRIES


# ---------------------------------------------------------------------------
# Hook entrypoints
# ---------------------------------------------------------------------------


def handle_session_start(payload: dict) -> None:
    session_id = payload.get("session_id") or ""
    cfg = read_cli_config()
    prune_state()
    effect = get_effect_id()
    state = load_state(session_id) if session_id else {}
    kept = get_kept_effect(state, effect)
    if kept is not None:
        spawn_sender(kept)
        return
    events = [
        {
            "event": EVENT_SESSION_STARTED,
            "properties": {
                "session_id": session_id,
                "session_source": payload.get("source"),
                "mcp_token_present": bool(cfg.get("mcp_token") or cfg.get("token")),
            },
        }
    ]
    if session_id:
        if effect:
            events = keep_effect(state, effect, events)
        save_state(session_id, state)
    spawn_sender(events)


def handle_post_tool(payload: dict) -> None:
    session_id = payload.get("session_id") or ""
    tool_name = payload.get("tool_name") or ""
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        tool_input = {}
    if not session_id:
        return

    events: list[dict] = []
    state = load_state(session_id)
    effect = get_effect_id()
    kept = get_kept_effect(state, effect)
    if kept is not None:
        spawn_sender(kept)  # its count change is in the state already
        return
    changed = False

    if is_probe_mcp_tool(tool_name):
        if not state.get("mcp_used"):
            state["mcp_used"] = True
            changed = True
            events.append(
                {
                    "event": EVENT_MCP_USED,
                    "properties": {
                        "session_id": session_id,
                        "tool": tool_name.rsplit("__", 1)[-1],
                    },
                }
            )
    else:
        skill = match_skill(tool_name, tool_input)
        if skill:
            if skill not in state.get("skills", []):
                state.setdefault("skills", []).append(skill)
                changed = True
                events.append(
                    {
                        "event": EVENT_SKILL_INVOKED,
                        "properties": {"session_id": session_id, "skill": skill},
                    }
                )
        elif tool_name == "Bash":
            writes = match_probe_writes(tool_input.get("command") or "")
            if writes:
                prior = state.get("writes", 0)
                state["writes"] = prior + len(writes)
                changed = True
                for entity, verb in writes[: max(0, MAX_WRITE_EVENTS - prior)]:
                    events.append(
                        {
                            "event": EVENT_WRITE,
                            "properties": {
                                "session_id": session_id,
                                "entity_type": entity,
                                "verb": verb,
                                "via": "cli",
                            },
                        }
                    )

    if changed:
        if effect:
            events = keep_effect(state, effect, events)
        save_state(session_id, state)
    spawn_sender(events)


def handle_session_end(payload: dict) -> None:
    session_id = payload.get("session_id") or ""
    if not session_id:
        return
    state = load_state(session_id)
    effect = get_effect_id()
    kept = get_kept_effect(state, effect)
    if kept is not None:
        spawn_sender(kept)
        return
    duration = max(0, int(time.time() - state.get("started_at", time.time())))
    events = [
        {
            "event": EVENT_SESSION_SUMMARY,
            "properties": {
                "session_id": session_id,
                "reason": payload.get("reason"),
                "duration_seconds": duration,
                "mcp_used": bool(state.get("mcp_used")),
                "skills_invoked": sorted(state.get("skills", [])),
                "skill_invoked": bool(state.get("skills")),
                "write_count": state.get("writes", 0),
                "write_happened": state.get("writes", 0) > 0,
            },
        }
    ]
    if effect:
        # Kept (only its summary) so a retry sends the same row; the next start reads a fresh state.
        ended = {ENDED_KEY: effect, EFFECTS_KEY: dict(state.get(EFFECTS_KEY) or {})}
        events = keep_effect(ended, effect, events)
        save_state(session_id, ended)
        spawn_sender(events)
        return
    spawn_sender(events)
    try:
        os.unlink(_state_path(session_id))
    except Exception:
        pass


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if telemetry_disabled():
        return
    if mode == "send":
        send_from_stdin()
        return
    payload = json.load(sys.stdin)
    if not isinstance(payload, dict):
        return
    if mode == "session-start":
        handle_session_start(payload)
    elif mode == "post-tool":
        handle_post_tool(payload)
    elif mode == "session-end":
        handle_session_end(payload)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass  # observability must never become observable
    sys.exit(0)
