"""the environment contract: what a context, a hook and a runtime may carry, and report consent."""

from __future__ import annotations

#: The CA of the person's own server, and the hosts it is good for (`tls/server_ca.py`, restated: this file is the
#: tap's too; tests/foundation/tls/test_server_ca.py holds them equal).
CA_BUNDLE_ENV = "PROBE_CA_BUNDLE"
CA_HOSTS_ENV = "PROBE_CA_HOSTS"
#: CA_BUNDLE_ENV may carry the certificates whole, past any other variable's bound.
MAX_CA_VALUE = 96 * 1024
#: What a request may carry as its `context` (plan X2): the environment the
#: action's (or `status.get`'s) child runs with, on top of the service's own
#: clean one. Where Probe and the agents keep their files, and how the CLI,
#: uv and what they run reach the network -- the variables a Finder-started
#: process imports from the login shell. Never a credential by name: no token, no
#: credentials, no PYTHONPATH. `PROBE_BASE_URL` and `base_url` both select only
#: the endpoint, matching Finder's fixed imported environment. A name outside this set is
#: refused, never dropped. The service also allows each coding agent's
#: session-id variable, read from the harness registry (`session_env`; not
#: written here: this file is the tap's too, and names no harness): a request
#: from inside an agent's session names it, so `probe.core.run` refuses what it
#: refuses there (the wizard actions in a daemon-recorded session). An id, never
#: a credential.
#: `tests/test_service_actions.py` keeps both covering every harness.
CONTEXT_ENV = frozenset(
    {
        "PROBE_CONFIG_PATH",
        # The opt-out of Probe's entries in each agent's sandbox config (service-only M3).
        "PROBE_SANDBOX_ACCESS",
        "CLAUDE_CONFIG_DIR",
        "CODEX_HOME",
        "PI_CODING_AGENT_DIR",
        "KIMI_CODE_HOME",
        "PROBE_CURSOR_HOME",
        "PROBE_ANTIGRAVITY_HOME",
        "XDG_CONFIG_HOME",
        "XDG_STATE_HOME",
        "XDG_DATA_HOME",
        "XDG_CACHE_HOME",
        "UV_TOOL_DIR",
        "UV_TOOL_BIN_DIR",
        "UV_CACHE_DIR",
        "PIPX_HOME",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "all_proxy",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "NODE_EXTRA_CA_CERTS",
        "CURL_CA_BUNDLE",
        "GIT_SSL_CAINFO",
        CA_BUNDLE_ENV,
        CA_HOSTS_ENV,
        "UV_INDEX_URL",
        "UV_EXTRA_INDEX_URL",
        "UV_DEFAULT_INDEX",
        "UV_INDEX",
        "UV_NATIVE_TLS",
        "PIP_INDEX_URL",
        "PIP_EXTRA_INDEX_URL",
        "NPM_CONFIG_REGISTRY",
        "PROBE_SESSION_STATE",
        "PROBE_SESSION_TRACKING",
        "PROBE_TELEMETRY",
        "PROBE_BASE_URL",
        # A team's own copy of the plugins' repository (`marketplace_prefetch.own_copy`).
        "PROBE_PLUGIN_GIT_URL",
    }
)
#: The credentials a process may hold in its environment (`probe.sdk.settings.settings`'s
#: env table), which outrank the CLI config's stored ones and which a request's
#: `context` never carries: a caller holding one does the work itself, since a
#: child of the service would act with another credential (or none).
#: `hooks/_service_call.py` keeps a copy (tests/test_service_cli_surfaces.py). PROBE_RUN_TOKEN (a run's token
#: forwarded over ssh) travels by name like the rest; the child's SDK takes it only as a run token
#: (`settings.read_env_token`).
CREDENTIAL_ENV = frozenset(
    {"PROBE_TOKEN", "PROBE_RUN_TOKEN", "PROBE_MCP_TOKEN", "PROBE_SERVICE_TOKEN", "PROBE_INGEST_TOKEN",
     "PROBE_HMAC_SECRET"}
)
#: `base_url` reaches the child as this variable (`probe.sdk.settings.settings.resolve`).
BASE_URL_ENV = "PROBE_BASE_URL"
#: `1` on a child the Probe service starts for a FENCED caller (a sandboxed agent, another network
#: namespace: `policy.confined`), else `0`: `action.run` sets it, and `cli.run` for a command it
#: runs. Never the caller's: not in CONTEXT_ENV, so a request's `context` cannot name it.
#: `probe uninstall` reads it (`probe.cli.install.uninstall.run`): a fenced caller never discards
#: unsent research, and never forces.
CALLER_FENCED_ENV = "PROBE_CALLER_FENCED"
#: Never a fenced caller's (service-only D2, #4274): where a child sends the stored login (its
#: endpoint, the config naming one) and through what (proxies, CA files: `SSL_CERT_FILE` replaces
#: the trusted CAs). A fenced caller's child takes the machine's own instead (its login shell's,
#: its CLI config). The one list: `probe.service.actions.caller.Fence` and the delivery service read it.
FENCE_ENDPOINT_NAMES = frozenset({
    "PROBE_CONFIG_PATH", "PROBE_BASE_URL", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy",
    "https_proxy", "no_proxy", "all_proxy", "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
    "NODE_EXTRA_CA_CERTS", "GIT_SSL_CAINFO", CA_BUNDLE_ENV, CA_HOSTS_ENV, "XDG_CONFIG_HOME",
})
#: What only the service sets on a `probe` command it runs (`cli.run`): the shim it serves and
#: that shim's start time (`probe.foundation.caller`), whether its caller is fenced, and its
#: launcher channel (`probe.sdk.run.launch.program`). Never the request's word (the command child
#: drops them from it), never the program `probe exec` starts (the shim's own child).
#: A fenced caller's command: the folder it may write in (`cli/fenced_paths.py`), the working folder of
#: the coding agent whose session it runs under, as this service read it (never the caller's word).
CALLER_WORKSPACE_ENV = "PROBE_CALLER_WORKSPACE"
SERVICE_OWNED_ENV = ("PROBE_CALLER_PID", "PROBE_CALLER_START", CALLER_FENCED_ENV, CALLER_WORKSPACE_ENV,
                     "PROBE_LAUNCHER_FD")
#: What an `action.run` request may carry as its `credentials` (service-only D11): the caller's
#: own credentials and the settings a run reads from the environment, for that child's
#: environment only (in memory: never journaled, never logged).
CARRIED_ENV = CREDENTIAL_ENV | frozenset({"PROBE_MCP_URL", "PROBE_WORKSPACE", "PROBE_PROJECT"})
MAX_CONTEXT_VALUE = 4096


def get_max_value(name: str, limit: int) -> int:
    """The longest value variable `name` may have where any other's is `limit`."""
    return MAX_CA_VALUE if name == CA_BUNDLE_ENV else limit


#: `hooks.run`'s `lane`s and the hook event each one serves: `hooks/dispatch.py`
#: LANE_EVENT, the argument each frozen hooks.json entry passes its dispatcher, and
#: the lanes only `harness_io.py --event` runs (Kimi Code's TurnStarted); the
#: two are held equal (tests/test_service_hooks_run.py).
HOOK_LANES = {
    "session-start": "SessionStart",
    "prompt": "UserPromptSubmit",
    "pre-compact": "PreCompact",
    "pre-tool": "PreToolUse",
    "post-tool": "PostToolUse",
    "session-end": "SessionEnd",
    "stop": "Stop",
    "turn-started": "TurnStarted",
}
#: `hooks.run {routes: "service"}` (codex-capture-fixes PR 3): the service runs
#: the event from its own copy of Probe's routes, for a frozen hook shim
#: (`service/hooks/proxy/DESIGN.md` holds the v1 contract). `routes` is the field
#: that tells this shape from the `plugin_root` one.
HOOK_ROUTES_SERVICE = "service"
#: The proxy contract's version: a request or queue file names it as `v` (1 when left out).
HOOK_PROXY_V = 1
#: `hooks.run {routes: "service", v: 2}`: an extension's event (pi), answered with actions (`hook_actions`).
#: Not frozen (the extension updates with the CLI); v1 above is untouched.
HOOK_PROXY_V2 = 2
#: v2's `reply`: the answer carries `actions` beside v1's four keys (`hook_actions`).
HOOK_REPLY_ACTIONS = "actions"
#: A proxied event's name (the harness's own `hook_event_name`) is at most this long.
MAX_HOOK_EVENT_NAME = 64
#: `hooks.run`'s `timeout_ms` when the caller names none: plan D28's wait, the
#: one a dispatcher gives a warm host before it runs the event itself.
HOOK_WAIT_MS = 300
MAX_HOOK_WAIT_MS = 60_000
#: `hooks.run {plugin_root}`'s `options` (passed after the lane): what a harness-run dispatcher
#: forwards (`hooks/dispatch.py` UNSHOWN). Never `--record-keeping`: only the queue runs that.
HOOK_RUN_OPTIONS = frozenset({"--unshown"})
#: `hooks.run {plugin_root, harness}`'s `root_env`: the variable the harness named the plugin's
#: folder by, which its routes read (`$ROOT`): Codex's, or Claude Code's (Kimi's adapter sets it too).
HOOK_RUN_ROOT_ENVS = frozenset({"PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT"})
#: `hooks.run {plugin_root, harness, wait}`: a held wait the service runs as slices (Claude Code's Stop
#: wake from the plugin's own `claude-reads.json`, service-only task 13), on the stop lane only.
HOOK_RUN_WAITS = frozenset({"reads"})
#: `statusline.render`'s payload (the status-line command's stdin, a string) is at most this long.
MAX_STATUSLINE_PAYLOAD = 256 * 1024
#: `hooks.run`'s `env` (the session's environment, as a harness hands its
#: hooks theirs): at most this many variables, each value at most this long,
#: as a recorder's (`recorders.MAX_ENV`).
MAX_HOOK_ENV = 200
MAX_HOOK_ENV_VALUE = 8192
#: `import.start`'s `env`: the CLI's WHOLE environment, which the import worker runs with (its credentials, its
#: agents', its trackers' keys). Never a hook's bound: a shell with Lmod, conda or CI variables passes 200, and an
#: import whose start is refused fails. As many variables, and values as long, as exec itself takes (Linux's
#: MAX_ARG_STRLEN, 128 KiB); the request's one wire line (`wire.MAX_LINE_BYTES`) bounds the total.
MAX_IMPORT_ENV = 4096
MAX_IMPORT_ENV_VALUE = 128 * 1024
MAX_HOOK_PATH = 4096
#: `hooks.queue`: one queued event, as JSON, is at most this big (its payload
#: and environment included: `hooks/dispatch.py` MAX_QUEUED_BYTES), and its id
#: is the dispatcher's: 32 lowercase hex digits.
MAX_HOOK_QUEUE_ITEM = 256 * 1024
#: A v2 shim's payload (`hooks.run` from a `client_version "2"` hello) is at most this many bytes, so its
#: one line stays under `wire.MAX_LINE_BYTES` (SHIM-V2 S9); v1's stays MAX_HOOK_QUEUE_ITEM.
MAX_HOOK_PAYLOAD_SHIM2 = 960 * 1024
MAX_HOOK_QUEUE_ENV = 1024
HOOK_EVENT_ID_LEN = 32
#: `hooks.queue`'s `env` keeps only what a record-keeping route reads (the rest
#: is dropped before it is stored: the queue is a file on disk, and an agent's
#: environment carries every credential its session was given): these names,
#: the harness's, Probe's, the XDG folders' and the locale's by prefix, and
#: never a name that looks like a secret (HOOK_QUEUE_ENV_SECRET) but Probe's own
#: API key, which the CLI already keeps on disk (0600) and `probe notes sync`
#: may need. `hooks/dispatch.py` `queue_env` keeps the same (a test holds them).
HOOK_QUEUE_ENV_NAMES = frozenset(
    {
        "HOME", "PATH", "USER", "LOGNAME", "SHELL", "LANG", "LANGUAGE", "TZ", "TMPDIR", "TERM",
        "PLUGIN_ROOT", "UV_TOOL_DIR", "UV_TOOL_BIN_DIR", "UV_CACHE_DIR", "PIPX_HOME",
        "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "no_proxy", "all_proxy",
        "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "CURL_CA_BUNDLE",
        "GIT_SSL_CAINFO",
        # A fenced caller's queued event (service-only D2, `caller.Fence`): never a user site of its own.
        "PYTHONNOUSERSITE",
    }
)
HOOK_QUEUE_ENV_PREFIXES = ("PROBE_", "CLAUDE", "CODEX_", "KIMI_", "PI_", "XDG_", "LC_")
HOOK_QUEUE_ENV_SECRET = ("TOKEN", "KEY", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "COOKIE", "AUTH")
HOOK_QUEUE_ENV_CREDENTIAL = "PROBE_TOKEN"


def proxy_userinfo(name: str, value: str) -> bool:
    """Is this a proxy variable whose URL carries a user (and a password):
    `http://user:secret@proxy:8080`, `user@proxy`? A credential, never stored."""
    if not name.upper().endswith("_PROXY"):
        return False
    return "@" in value.split("://", 1)[-1].split("/", 1)[0]


def hook_queue_env(env: dict) -> dict:
    """The part of a queued event's environment that is kept (HOOK_QUEUE_ENV_*,
    never a proxy URL with credentials in it)."""
    kept = {}
    for name, value in env.items():
        if proxy_userinfo(name, value):
            continue
        if name != HOOK_QUEUE_ENV_CREDENTIAL:
            upper = name.upper()
            if any(word in upper for word in HOOK_QUEUE_ENV_SECRET):
                continue
            if name not in HOOK_QUEUE_ENV_NAMES and not name.startswith(HOOK_QUEUE_ENV_PREFIXES):
                continue
        kept[name] = value
    return kept

#: `outbox.drain` / `box.watch`'s `env`: the caller's environment as far as
#: the service's drain and box watcher read it (its PROBE_* settings and knobs,
#: where config and state live, the network's proxy and certificates). A
#: credential travels only by its own name (`CREDENTIAL_ENV`, plan D11): into
#: that child's environment, never stored; `secret_env` names stay refused.
RUNTIME_ENV_NAMES = frozenset(
    {
        "PATH",
        "LANG",
        "TZ",
        "TMPDIR",
        "VIRTUAL_ENV",
        "REQUESTS_CA_BUNDLE",
        "CURL_CA_BUNDLE",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "no_proxy",
        "all_proxy",
    }
)
RUNTIME_ENV_PREFIXES = ("PROBE_", "XDG_", "PYTHON", "LC_", "CONDA_", "SSL_", "LD_", "DYLD_")
#: A PROBE_* name with one of these in it is a credential (PROBE_TOKEN,
#: PROBE_INGEST_TOKEN, PROBE_HMAC_SECRET, ...): never sent, never accepted.
SECRET_ENV_WORDS = ("TOKEN", "SECRET", "PASSWORD", "KEY")
#: `telemetry.send`'s `entries`: at most this many (the SDK sender's own queue).
MAX_TELEMETRY_ENTRIES = 256


def secret_env(name: str) -> bool:
    """A Probe credential's variable (`PROBE_TOKEN` and the like)."""
    return name.startswith("PROBE_") and any(word in name for word in SECRET_ENV_WORDS)


def runtime_env_name(name: str) -> bool:
    """A variable `outbox.drain` / `box.watch` take in `env`."""
    return (name in RUNTIME_ENV_NAMES or name.startswith(RUNTIME_ENV_PREFIXES)) and not secret_env(name)


#: What a fenced caller's request may never set for the service's work (plan D25, H-2): where its
#: HTTP goes and whom it trusts (proxies, CAs, the API's address, the config that names it, by
#: PROBE_CONFIG_PATH or by XDG_CONFIG_HOME, which moves the same file). The service's own are used
#: instead. One list for every gate: `api.call`, `outbox.drain`, `box.watch`, and the machine
#: service's `Fence` (lane L1).
#: `FENCE_ENDPOINT_NAMES` (above), and every name of these shapes, in either case (`https_proxy`, `SSL_*`).
FENCE_ENDPOINT_SUFFIXES = ("_PROXY",)
FENCE_ENDPOINT_PREFIXES = ("SSL_",)


def is_fence_endpoint_name(name: str) -> bool:
    """A variable a fenced caller's request may not pass on (`FENCE_ENDPOINT_NAMES`)."""
    upper = name.upper()
    return upper in FENCE_ENDPOINT_NAMES or upper.endswith(FENCE_ENDPOINT_SUFFIXES) or upper.startswith(
        FENCE_ENDPOINT_PREFIXES)


def drop_fence_endpoint_names(env: dict) -> dict:
    """`env` without what a fenced caller may not set (`is_fence_endpoint_name`)."""
    return {name: value for name, value in env.items() if not is_fence_endpoint_name(name)}


#: `session.register`'s optional `report_env` (crash-report plan B2): whether
#: the registrant's own environment allows the Probe service to send the Probe
#: team an automatic diagnostic report about its session. A bool; absent from
#: an older registrant, which then counts as "no".
REPORT_ENV = "report_env"
_REPORTS_OFF = frozenset({"off", "0", "false", "no", "disabled"})
#: The variables a report's consent reads (`report_policy`), never more of an environment.
CONSENT_VARS = ("PROBE_TELEMETRY", "PROBE_DIAGNOSTICS", "PROBE_BASE_URL")
#: `service.hello`'s optional `consent` (N7): the caller's own CONSENT_VARS that are set. The machine
#: service keeps a caller's opt-out as a voter (`watch.CallerVotes`); an older service ignores it.
HELLO_CONSENT = "consent"
#: One value's longest: a longer switch is cut to it, a longer backend sent as OVERLONG_BASE_URL.
CONSENT_VALUE_MAX = 2048
#: What a caller's backend past CONSENT_VALUE_MAX is sent as: not Probe's hosted one, so a no (fail closed).
OVERLONG_BASE_URL = "unreadable:too-long"
#: ...and one whose config file cannot be read.
UNREADABLE_BACKEND = "unreadable:config"
#: What every child the service starts for the machine carries (`analytics.WORKER_SURFACE_ENV`, S4): its
#: switches are the service's own doing (the login shell's and the voters' noes), so it votes nothing, or
#: one no would renew itself through each drainer started in its window.
SERVICE_CHILD_ENV = ("PROBE_TELEMETRY_SURFACE", "service")
#: What a process Probe starts with its own switches off carries (an update's smoke test, a daemon's
#: command): that `off` is Probe's doing, not the person's, so it votes nothing either.
SKIP_VOTE_ENV = ("PROBE_CONSENT_VOTE", "skip")


def get_consent_env(environ) -> dict:
    """The CONSENT_VARS `environ` sets, as `service.hello`'s `consent` carries them; none for a process
    Probe set the switches of (SERVICE_CHILD_ENV, SKIP_VOTE_ENV)."""
    if any(environ.get(name) == value for name, value in (SERVICE_CHILD_ENV, SKIP_VOTE_ENV)):
        return {}
    found = {name: _cut_consent_value(name, environ[name]) for name in CONSENT_VARS
             if isinstance(environ.get(name), str)}
    server = _get_consent_server(environ)
    # Its config file is one the service does not read: what it says goes along, when that is a no.
    return found if _is_hosted(server) else {**found, BASE_URL_ENV: _cut_consent_value(BASE_URL_ENV, server)}


def _cut_consent_value(name: str, value: str) -> str:
    """A switch as read (`strip`), cut to CONSENT_VALUE_MAX; a longer backend is never judged hosted (a cut
    URL could read as another host), so it is sent as one that says no."""
    if name != BASE_URL_ENV:
        return value.strip()[:CONSENT_VALUE_MAX]
    return value if len(value) <= CONSENT_VALUE_MAX else OVERLONG_BASE_URL


def _get_consent_server(env) -> str:
    """The backend `env` names: `PROBE_BASE_URL`, else the saved one in the config file its `PROBE_CONFIG_PATH` or
    `XDG_CONFIG_HOME` names. "" for none and for no such file; a file that cannot be read is no backend of ours."""
    named, path, folder = (env.get(name) for name in (BASE_URL_ENV, "PROBE_CONFIG_PATH", "XDG_CONFIG_HOME"))
    if not path and folder and isinstance(folder, str):
        path = f"{folder}/probe/config.json"
    if named or not isinstance(path, str) or not path:
        return named or ""
    return _get_config_read(path).get_server()


#: How long a process's first requests wait for its config file, all together: a job on a network disk that stalled
#: goes on without it.
CONFIG_READ_WAIT_S = 0.5


class _ConfigRead:
    """The server one config file names, read once in a thread of its own: every request to the service asks for it."""

    def __init__(self, path: str) -> None:
        import os
        import threading
        import time

        self._path, self._pid = path, os.getpid()
        self._is_done = threading.Event()
        self._server = UNREADABLE_BACKEND
        self._deadline = time.monotonic() + CONFIG_READ_WAIT_S

    def start(self) -> None:
        import threading

        try:
            threading.Thread(target=self._read, name="probe-config-read", daemon=True).start()
        except RuntimeError:  # no more threads here, or the process is ending: as a file that cannot be read
            self._is_done.set()

    def is_lost(self) -> bool:
        """A fork took the process and left the reading thread behind."""
        import os

        return not self._is_done.is_set() and self._pid != os.getpid()

    def get_server(self) -> str:
        """The server, or UNREADABLE_BACKEND until it is known. Waits only up to CONFIG_READ_WAIT_S after the start."""
        import time

        left = self._deadline - time.monotonic()
        if left > 0 and not self._is_done.is_set():
            self._is_done.wait(left)
        return self._server

    def _read(self) -> None:
        import json
        import os

        try:
            with open(os.path.expanduser(self._path), encoding="utf-8") as handle:
                data = json.load(handle)
            contexts = data.get("contexts")
            if isinstance(contexts, dict):
                data = contexts.get(data.get("current_context") or "default") or {}
            self._server = str(data.get("base_url") or "")
        except FileNotFoundError:
            self._server = ""
        except (OSError, ValueError, AttributeError, RecursionError):
            pass
        finally:
            self._is_done.set()


#: config path -> its one read in this process.
_config_reads: dict = {}


def _get_config_read(path: str) -> _ConfigRead:
    found = _config_reads.get(path)
    if found is not None and not found.is_lost():
        return found
    if found is not None:
        _config_reads.pop(path, None)
    mine = _ConfigRead(path)
    kept = _config_reads.setdefault(path, mine)  # one of two threads asking at once starts it
    if kept is mine:
        mine.start()
    return kept


def get_opt_outs(env) -> dict:
    """What `env`'s report switches come to (N7), each on its own: `PROBE_TELEMETRY=off` for telemetry
    off or a `PROBE_BASE_URL` that is not Probe's hosted service, `PROBE_DIAGNOSTICS=off` for diagnostics
    off. Empty when it allows (`report_consent`). Holds no URL, so it is what a vote keeps."""
    out = {}
    if _is_off(env, "PROBE_TELEMETRY") or not _is_hosted(_get_consent_server(env)):
        out["PROBE_TELEMETRY"] = "off"
    if _is_off(env, "PROBE_DIAGNOSTICS"):
        out["PROBE_DIAGNOSTICS"] = "off"
    return out


def report_consent(env) -> bool:
    """`report_env` for a registrant whose environment is `env` (a tap, pi
    through the tap): `PROBE_TELEMETRY` or `PROBE_DIAGNOSTICS` off, or a
    `PROBE_BASE_URL` that is not Probe's hosted service (https, `prbe.ai` or a
    subdomain), says no. The rule of `probe.analytics.report_policy.allowed(env)`
    with no CLI config, restated for the tap, which cannot import `probe`
    (tests/test_service_watch.py holds the two equal). The service takes the
    bool as said (it holds none of the registrant's variables), and the report
    child, handed `{}` for such a session, checks only the CLI config's
    backend: this is the one place the session's own opt-outs are read."""
    return not get_opt_outs(env)


def _is_off(env, name: str) -> bool:
    value = env.get(name)
    return isinstance(value, str) and value.strip().lower() in _REPORTS_OFF


def _is_hosted(base_url: str) -> bool:
    if not base_url:
        return True
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(base_url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    return parts.scheme == "https" and (host == "prbe.ai" or host.endswith(".prbe.ai"))
