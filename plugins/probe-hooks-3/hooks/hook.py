"""Probe's hook shim, v3: hands one hook event to this computer's own Probe service, within a cap per event.

FROZEN once a release lists it. A harness trusts this folder by its bytes (Codex
hashes every file), so it is never edited: a change ships as a new plugin.
Builtin modules only, run as `python3 -I -S -B`, so nothing is ever written
here and the user's PYTHONPATH never reaches it. v2's bytes but the folder rule
(~/plans/machine-key-binding/PLAN.md section 14.11): it finds the folder the
service on this computer uses, even where clones share a machine id and a home,
and queues only into a folder that is already there. Its wire is v2's: v1 of
agent/src/probe/service/hooks/proxy/DESIGN.md, plus the fields of
~/plans/hooks-never-block/SHIM-V2.md section 3, sent only to a service whose
hello lists `hooks.proxy.shim2`.

    hook.py --harness <id> --event <Event> --timeout <s> [--wait reads]

Fails open: exit 0 unless an answer asks for another code, and never past the
event's cap (hello 0.5 s; 1.5-5 s per kind; the entry's `caps` may change them).
"""

import os
import sys
import time

#: The shim's own start: every cap is timed from here.
STARTED = time.monotonic()
#: Seconds kept back from the harness's own timeout, for printing the answer.
MARGIN_S = 0.3
#: No cap is shorter than this, whatever the entry says.
MIN_CAP_S = 0.2
#: Kept back inside each cap for a miss's tail (the queue file, then the runner by Popen, then exit), so the whole
#: call fits its cap: measured 8-15 ms on Linux and 35-55 ms on a Mac. A payload too big for a queue file is cut
#: first (`fit_payload`: a 2 MB one took ~45 ms), which can run past the cap; MARGIN_S still bounds it.
MISS_TAIL_S = 0.07
#: Claude Code ends a session's hooks at this, unless the variable says otherwise.
CLAUDE_SESSION_END_S = 1.5
#: One `hooks.run` waits at most this long (the service's cap).
MAX_WAIT_MS = 60000
#: A UNIX socket path longer than this moves to the folder `<folder>/socket-dir` names (the service's rule).
MAX_SOCKET_PATH = 100
MAX_ENV = 200
MAX_ENV_VALUE = 8192
#: The most of stdin, of one reply line and of the entry file that is read.
MAX_STDIN = 2 * 1024 * 1024
MAX_REPLY = 2 * 1024 * 1024
MAX_ENTRY = 64 * 1024
#: One wire line (the service's `wire.MAX_LINE_BYTES`, less room for the rest).
MAX_LINE = 1024 * 1024 - 4096
#: A payload's bytes: an older service's limit, and one that lists CAP_SHIM2.
MAX_PAYLOAD_V1 = 256 * 1024
MAX_PAYLOAD_SHIM2 = 960 * 1024
#: A queue file, whole (the service's MAX_HOOK_QUEUE_ITEM), and the most files waiting.
MAX_QUEUE_ITEM = 256 * 1024
MAX_QUEUE_FILES = 4096
#: The runner is started detached at most once per this many seconds per machine.
RUNNER_EVERY_S = 10.0
#: An in-line runner (start events on a dead socket) is not started with less than this left.
RUNNER_MIN_S = 0.5
#: A wait: asks again at least this long after the last ask began (or `again_ms`, clamped to 1-60 s),
#: backs off on misses, gives up after WAIT_MISS_LIMIT_S of misses in a row, re-reads the entry each second.
WAIT_AGAIN_S = 1.0
WAIT_AGAIN_MAX_S = 60.0
WAIT_BACKOFF_S = (2.0, 4.0, 8.0, 16.0, 30.0)
WAIT_MISS_LIMIT_S = 120.0
#: Harnesses whose `--wait reads` hold blocks the turn (agy has no async hook). Only theirs ends after
#: WAIT_HELLO_MISSES hellos in a row go unanswered (~7.5 s): a frozen service answers no hello, while a busy one
#: does. During their held slice a fresh hello asks at most every WAIT_PROBE_S. Every other hold (Claude Code's async
#: wake, Cursor's parallel stop) waits out WAIT_MISS_LIMIT_S, so a service restart never ends it.
BLOCKING_HOLDS = ("antigravity",)
WAIT_HELLO_MISSES = 3
WAIT_PROBE_S = 2.0
WAIT_SLICE_GRACE_S = 2.0
WAIT_LOOK_S = 1.0
#: The hello cap a service lists when it takes v2's fields (`wait_ms`, `budget_ms`, `cut`, receipts, `again_ms`).
CAP_SHIM2 = "hooks.proxy.shim2"
#: Each kind's cap in ms; the entry's `caps` object may change any of them (clamped).
BAKED_CAPS_MS = {
    "hello": 500, "tripped": 300, "gate_tool": 2000, "gate_prompt": 3000,
    "turn_end": 3000, "start": 5000, "end": 1500, "record": 1500,
}
#: Event (lowercased, any harness) -> kind; any other event is `record`.
KINDS = {
    "pretooluse": "gate_tool", "permissionrequest": "gate_tool", "beforemcpexecution": "gate_tool",
    "userpromptsubmit": "gate_prompt", "beforesubmitprompt": "gate_prompt", "turnstarted": "gate_prompt",
    "stop": "turn_end", "subagentstop": "turn_end",
    "sessionstart": "start", "subagentstart": "start",
    "sessionend": "end", "interrupt": "end",
}
#: Kinds never queued: tool gates have no record-keeping route to run late.
NO_QUEUE_KINDS = frozenset(("gate_tool",))
#: The detached runner's request names this event and `"recover": true`: it starts or trips, never runs it.
RECOVER_EVENT = "ProbeRecover"
#: A field a cut never touches, and the text a cut field becomes.
NEVER_CUT = frozenset(("tool_input",))
CUT_MIN = 1024
CUT_TEXT = "[cut by probe-hooks-2: %d bytes]"
#: What of the environment the service is handed, by name and by prefix.
ENV_NAMES = frozenset((
    "HOME", "PATH", "USER", "LOGNAME", "SHELL", "TMPDIR", "LANG", "LANGUAGE", "TZ", "TERM",
    "VIRTUAL_ENV", "CONDA_PREFIX", "PLUGIN_ROOT", "PLUGIN_DATA",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "no_proxy", "all_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
    "GIT_SSL_CAINFO", "UV_TOOL_DIR", "UV_TOOL_BIN_DIR", "UV_CACHE_DIR", "PIPX_HOME",
))
ENV_PREFIXES = ("PROBE_", "PRBE_", "CLAUDE", "CODEX_", "KIMI_", "PI_", "XDG_", "LC_", "CURSOR_")
#: A queue file is on disk: no name that looks like a secret but Probe's own key.
QUEUE_SECRET_WORDS = ("TOKEN", "KEY", "SECRET", "PASSWORD", "PASSWD", "CREDENTIAL", "COOKIE", "AUTH")
QUEUE_CREDENTIAL = "PROBE_TOKEN"
#: Linux's machine id files, the boot id and the kernel's first pid namespace (the service's `paths.py`).
MACHINE_ID_FILES = ("/etc/machine-id", "/var/lib/dbus/machine-id")
BOOT_ID_FILE = "/proc/sys/kernel/random/boot_id"
ROOT_PID_NAMESPACE = "pid:[4026531836]"
#: `<root>/<key>/host.json`: the host that claimed a key on this home (`paths._claim_key`), read up to MAX_CLAIM.
HOST_CLAIM = "host.json"
MAX_CLAIM = 4096
#: A Mac's own hint, written by its service: `confstr(_CS_DARWIN_USER_DIR)` (this Mac's `/var/folders/.../0/`,
#: never shared by a home on another Mac) joined with HOST_HINT.
DARWIN_USER_DIR = 65536
HOST_HINT = "ai.prbe.probe-service.machine-key"

_K = (
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
)
_M = 0xFFFFFFFF


def _rotr(x, n):
    return ((x >> n) | (x << (32 - n))) & _M


def sha256_hex(data):
    """SHA-256 of `data` (bytes), hex: `hashlib` is not builtin everywhere."""
    h = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19]
    data = bytes(data) + b"\x80" + b"\x00" * ((55 - len(data)) % 64) + (len(data) * 8).to_bytes(8, "big")
    for start in range(0, len(data), 64):
        w = [int.from_bytes(data[start + i:start + i + 4], "big") for i in range(0, 64, 4)]
        for t in range(16, 64):
            s0 = _rotr(w[t - 15], 7) ^ _rotr(w[t - 15], 18) ^ (w[t - 15] >> 3)
            s1 = _rotr(w[t - 2], 17) ^ _rotr(w[t - 2], 19) ^ (w[t - 2] >> 10)
            w.append((w[t - 16] + s0 + w[t - 7] + s1) & _M)
        a, b, c, d, e, f, g, k = h
        for t in range(64):
            t1 = (k + (_rotr(e, 6) ^ _rotr(e, 11) ^ _rotr(e, 25)) + ((e & f) ^ (~e & g)) + _K[t] + w[t]) & _M
            t2 = ((_rotr(a, 2) ^ _rotr(a, 13) ^ _rotr(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) & _M
            a, b, c, d, e, f, g, k = (t1 + t2) & _M, a, b, c, (d + t1) & _M, e, f, g
        h = [(x + y) & _M for x, y in zip(h, (a, b, c, d, e, f, g, k))]
    return "".join("%08x" % x for x in h)


# -- where the service is (`_service_paths.py`'s rules, frozen here) -----------

def service_root():
    """`~/.local/state/probe/service`, from $HOME as the service reads it."""
    home = os.path.expanduser("~")
    parts = [p for p in home.split("/") if p and p != "."]
    return "/" + "/".join(parts + [".local", "state", "probe", "service"])


def _read_text(path, limit=4096):
    try:
        with open(path, "rb") as handle:
            return handle.read(limit).decode("ascii", "replace").strip()
    except OSError:
        return ""


def _darwin_uuid(deadline):
    """The Mac's IOPlatformUUID, from `ioreg` (the service's fallback for it), killed at `deadline`."""
    import select

    try:
        read_end, write_end = os.pipe()
        pid = os.fork()
    except OSError:
        return None
    if pid == 0:
        try:
            null = os.open(os.devnull, os.O_RDWR)
            os.dup2(null, 0)
            os.dup2(write_end, 1)
            os.dup2(null, 2)
            os.execv("/usr/sbin/ioreg", ["ioreg", "-rd1", "-c", "IOPlatformExpertDevice"])
        finally:
            os._exit(127)
    os.close(write_end)
    chunks, is_done = [], False
    try:
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([read_end], [], [], left)[0]:
                break
            chunk = os.read(read_end, 65536)
            if not chunk:
                is_done = True
                break
            chunks.append(chunk)
    except (OSError, ValueError):
        pass
    os.close(read_end)
    if not is_done:
        try:
            os.kill(pid, 9)
        except OSError:
            pass
    try:
        os.waitpid(pid, 0)
    except OSError:
        pass
    for line in b"".join(chunks).decode("utf-8", "replace").splitlines():
        if '"IOPlatformUUID"' in line and "=" in line:
            return line.split("=", 1)[1].strip().strip('"').upper() or None
    return None


def hash_key(*parts):
    """`sha256("probe-service\\0" + parts joined by NUL)[:16]`: a machine folder's name (`paths._hash_key`)."""
    return sha256_hex(b"probe-service\0" + "\0".join(parts).encode("utf-8", "replace"))[:16]


def get_host_name():
    """The host name as the service reads it (`socket.gethostname`)."""
    try:
        import _socket as sockets
    except ImportError:
        import socket as sockets
    return sockets.gethostname()


def get_pid_namespace():
    """This process's pid namespace (`pid:[<inode>]`), or "" (`paths.get_pid_namespace`)."""
    try:
        return os.readlink("/proc/self/ns/pid")
    except OSError:
        return ""


def _is_key(text):
    return len(text) == 16 and all(c in "0123456789abcdef" for c in text)


def read_line(path, encoding="utf-8"):
    """A small file's whole text, stripped, read as the service reads it (bad bytes replaced); "" when unreadable."""
    try:
        with open(path, encoding=encoding, errors="replace") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def read_machine_id():
    """Linux's machine id as its file holds it, or "" (`paths._read_machine_id_file`)."""
    for name in MACHINE_ID_FILES:
        value = read_line(name, "ascii")
        if value:
            return value
    return ""


class _JsonRules:
    """`json.loads`'s own settings, for its C scanner (`json.decoder.JSONDecoder`'s defaults; `array_hook` from 3.15)."""

    strict, object_hook, object_pairs_hook, array_hook, parse_float, parse_int = True, None, None, None, float, int
    parse_constant = {"-Infinity": float("-inf"), "Infinity": float("inf"), "NaN": float("nan")}.__getitem__


def load_json(text):
    """One JSON value from `text` as `json.loads` reads it, by its C scanner (importing `json` costs ~7 ms of `re`),
    or by `json.loads` itself where this Python has no such scanner or one that wants other settings (a private
    API: PyPy, a later CPython). Raises ValueError on anything `json.loads` refuses."""
    if text.startswith("\ufeff"):
        raise ValueError("a byte order mark")
    space = " \t\n\r"
    start = len(text) - len(text.lstrip(space))
    try:
        import _json

        value, end = _json.make_scanner(_JsonRules)(text, start)
    except StopIteration:
        raise ValueError("not JSON") from None
    except (ValueError, RecursionError):
        raise
    except Exception:  # noqa: BLE001 -- not this Python's scanner: json's own reader
        import json

        return json.loads(text)
    if end + len(text[end:]) - len(text[end:].lstrip(space)) != len(text):
        raise ValueError("trailing data")
    return value


def get_claimed_key(root):
    """Any system but a Mac: `paths._settle_machine_key` and `_claim_key`, read only. The machine id's key, unless
    another host claimed it on this home (a clone): then the key of the id and this host name. None while that
    folder's claim is missing, unreadable or damaged: the service settles it, a shim never writes one."""
    host = get_host_name()
    machine = read_machine_id() or host or "localhost"
    key = hash_key(machine)
    if machine != read_machine_id() or not os.path.isdir(os.path.join(root, key)):
        return key  # a host name's key is never claimed; no folder: no service has used this key yet
    try:
        with open(os.path.join(root, key, HOST_CLAIM), "rb") as handle:
            raw = handle.read(MAX_CLAIM)
        claim = load_json(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 -- unreadable or damaged: the service settles it
        return None
    if not isinstance(claim, dict):
        return None
    if claim.get("host") == host:
        return key
    # The same boot is this machine: renamed (the same pid namespace), or itself, which a container never outranks.
    boot = read_line(BOOT_ID_FILE)
    if boot and claim.get("boot") == boot and get_pid_namespace() in (claim.get("pidns"), ROOT_PID_NAMESPACE):
        return key
    return hash_key(machine, host or "localhost")


def get_darwin_key(root, deadline):
    """A Mac's key: the hint its service wrote in this Mac's own folder when that key's entry is there, else the
    hardware UUID's (`ioreg`, killed at `deadline`). None: no UUID."""
    try:
        folder = os.confstr(DARWIN_USER_DIR)
    except (OSError, ValueError):
        folder = None
    if folder and folder.startswith("/"):
        hint = _read_text(os.path.join(folder, HOST_HINT), 64)
        if _is_key(hint) and os.path.isfile(os.path.join(root, hint, "hook-entry.json")):
            return hint
    found = _darwin_uuid(deadline)
    return hash_key(found) if found else None


def machine_dir(root, deadline):
    """This computer's service folder, `paths.service_dir()` under the default root; None when unsure (the
    event then fails open: no connect, no queue, no runner)."""
    key = get_darwin_key(root, deadline) if sys.platform == "darwin" else get_claimed_key(root)
    return os.path.join(root, key) if key else None


def socket_in(folder):
    """`<folder>/service.sock`, or, when too long, `service.sock` in the folder the `<folder>/socket-dir` link
    names (absolute only), else the long path (`paths._socket_in`)."""
    path = os.path.join(folder, "service.sock")
    if len(os.fsencode(path)) <= MAX_SOCKET_PATH:
        return path
    try:
        short = os.readlink(os.path.join(folder, "socket-dir"))
    except OSError:
        return path
    return os.path.join(short, "service.sock") if os.path.isabs(short) else path


def load_entry(folder):
    """`<folder>/hook-entry.json` as a dict; {} when missing or unreadable."""
    try:
        with open(os.path.join(folder, "hook-entry.json"), "rb") as handle:
            raw = handle.read(MAX_ENTRY + 1)
        entry = parse(raw.decode("utf-8", "replace")) if len(raw) <= MAX_ENTRY else None
    except Exception:  # noqa: BLE001 -- any broken entry reads as none
        entry = None
    return entry if isinstance(entry, dict) else {}


def is_tripped(entry):
    """The breaker is open: the entry holds a `tripped` object (its `socket` is then the responder's)."""
    return isinstance(entry.get("tripped"), dict)


def get_caps(entry, budget):
    """Each kind's cap in seconds: baked, or the entry's `caps` (ms), within [MIN_CAP_S, budget - MARGIN_S]."""
    given = entry.get("caps") if isinstance(entry.get("caps"), dict) else {}
    top = budget - MARGIN_S
    caps = {}
    for kind, baked in BAKED_CAPS_MS.items():
        value = given.get(kind)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            value = baked
        caps[kind] = min(max(value / 1000.0, MIN_CAP_S), top)
    return caps


# -- JSON, without `json` (an extension module: tens of ms per event) -----------

_ESCAPES = {0x22: '\\"', 0x5C: "\\\\"}
_ESCAPES.update((c, "\\u%04x" % c) for c in range(32))
_UNESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}


def quote(text):
    """A JSON string (a lone surrogate is escaped when the line is encoded)."""
    return '"' + text.translate(_ESCAPES) + '"'


def to_wire(text):
    return text.encode("utf-8", "backslashreplace")


def dump(value):
    """`value` (parsed by `parse`) as JSON text."""
    if isinstance(value, str):
        return quote(value)
    if value is True:
        return "true"
    if value is False:
        return "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, dict):
        return "{" + ",".join(quote(k) + ":" + dump(v) for k, v in value.items()) + "}"
    return "[" + ",".join(dump(v) for v in value) + "]"


def parse(text):
    """One JSON value from `text`. Raises ValueError (or IndexError) on anything else."""
    value, end = _value(text, _skip(text, 0))
    if _skip(text, end) != len(text):
        raise ValueError("trailing data")
    return value


def parse_members(text, decode_at=None):
    """The whole members of a JSON object `text` cut short (stdin past MAX_STDIN): those before the cut.
    `decode_at(text, i) -> (value, end)` reads one value (default: this file's parser)."""
    decode_at = decode_at or _value
    out = {}
    try:
        i = _skip(text, 0)
        if text[i] != "{":
            return out
        i += 1
        while True:
            key, i = _string(text, _skip(text, i))
            i = _skip(text, i)
            if text[i] != ":":
                return out
            value, i = decode_at(text, _skip(text, i + 1))
            out[key] = value
            i = _skip(text, i)
            if text[i] != ",":
                return out
            i += 1
    except (ValueError, IndexError, KeyError, RecursionError, StopIteration):
        return out


def get_codec():
    """(loads, dumps, decode_at) by `json`'s C parser when there (only a cut needs it: its import is paid
    then; 1.4 MB of small objects took 2 s in this file's parser), else this file's."""
    try:
        import json
    except ImportError:
        return parse, dump, _value
    return (json.loads, lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":")),
            json.JSONDecoder().raw_decode)


def _skip(s, i):
    while i < len(s) and s[i] in " \t\r\n":
        i += 1
    return i


def _value(s, i):
    c = s[i]
    if c == "{":
        out = {}
        i = _skip(s, i + 1)
        if s[i] == "}":
            return out, i + 1
        while True:
            key, i = _string(s, _skip(s, i))
            i = _skip(s, i)
            if s[i] != ":":
                raise ValueError("expected :")
            out[key], i = _value(s, _skip(s, i + 1))
            i = _skip(s, i)
            if s[i] == "}":
                return out, i + 1
            if s[i] != ",":
                raise ValueError("expected ,")
            i += 1
    if c == "[":
        items = []
        i = _skip(s, i + 1)
        if s[i] == "]":
            return items, i + 1
        while True:
            item, i = _value(s, _skip(s, i))
            items.append(item)
            i = _skip(s, i)
            if s[i] == "]":
                return items, i + 1
            if s[i] != ",":
                raise ValueError("expected ,")
            i += 1
    if c == '"':
        return _string(s, i)
    for word, value in (("true", True), ("false", False), ("null", None)):
        if s.startswith(word, i):
            return value, i + len(word)
    j = i
    while j < len(s) and s[j] in "+-0123456789.eE":
        j += 1
    number = s[i:j]
    if not number:
        raise ValueError("unexpected character")
    return (float(number) if any(ch in number for ch in ".eE") else int(number)), j


def _string(s, i):
    if s[i] != '"':
        raise ValueError("expected a string")
    out = []
    i += 1
    while True:
        end, slash = s.find('"', i), s.find("\\", i)
        if end < 0:
            raise ValueError("unterminated string")
        if slash < 0 or end < slash:
            out.append(s[i:end])
            return "".join(out), end + 1
        out.append(s[i:slash])
        kind = s[slash + 1]
        if kind != "u":
            out.append(_UNESCAPES[kind])
            i = slash + 2
            continue
        code, i = int(s[slash + 2:slash + 6], 16), slash + 6
        if 0xD800 <= code < 0xDC00 and s.startswith("\\u", i):
            low = int(s[i + 2:i + 6], 16)
            if 0xDC00 <= low < 0xE000:
                code, i = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00), i + 6
        out.append(chr(code))


# -- the event --------------------------------------------------------------

def parse_args(argv):
    """`--harness`, `--event`, `--timeout`, `--wait` -> dict, or None when unusable."""
    found = {}
    for i in range(0, len(argv) - 1, 2):
        if argv[i] in ("--harness", "--event", "--timeout", "--wait"):
            found[argv[i][2:]] = argv[i + 1]
    harness, event = found.get("harness", ""), found.get("event", "")
    if not harness or not event or not event.isalpha() or not all(c.islower() or c.isdigit() or c == "_" for c in harness):
        return None
    try:
        found["timeout"] = float(found.get("timeout") or 5)
    except ValueError:
        found["timeout"] = 5.0
    return found


def budget_s(harness, event, timeout, environ):
    """The event's own limit: its entry's timeout, or the harness's shorter session-end limit."""
    if event == "SessionEnd" and harness == "claude_code":
        try:
            return min(timeout, float(environ.get("CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS") or "") / 1000.0)
        except ValueError:
            return min(timeout, CLAUDE_SESSION_END_S)
    if event == "SessionEnd" and harness == "codex":
        return min(timeout, 3.0)
    return timeout


def get_kind(event):
    return KINDS.get(event.lower(), "record")


def read_stdin(deadline):
    """The hook's stdin, read until EOF, `deadline` or MAX_STDIN -> (text, is_whole)."""
    import select

    chunks, size, is_whole = [], 0, False
    try:
        while size < MAX_STDIN:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([0], [], [], left)[0]:
                break
            chunk = os.read(0, 65536)
            if not chunk:
                is_whole = True
                break
            chunks.append(chunk)
            size += len(chunk)
    except (OSError, ValueError):
        pass
    return b"".join(chunks)[:MAX_STDIN].decode("utf-8", "replace"), is_whole


def pick_env(environ):
    """The environment the service is handed: ENV_NAMES and ENV_PREFIXES, within its caps."""
    kept = {}
    for name in sorted(environ):
        value = environ[name]
        if (name in ENV_NAMES or name.startswith(ENV_PREFIXES)) and "=" not in name and len(name) <= 256 \
                and len(value) <= MAX_ENV_VALUE and "\0" not in value:
            kept[name] = value
            if len(kept) >= MAX_ENV:
                break
    return kept


def queue_env(env):
    """`env` as a queue file may hold it: no secret-looking name, no proxy with a user in it."""
    kept = {}
    for name, value in env.items():
        if name.upper().endswith("_PROXY") and "@" in value.split("://", 1)[-1].split("/", 1)[0]:
            continue
        if name != QUEUE_CREDENTIAL and any(word in name.upper() for word in QUEUE_SECRET_WORDS):
            continue
        kept[name] = value
    return kept


def env_json(env):
    return "{" + ",".join(quote(k) + ":" + quote(v) for k, v in env.items()) + "}"


def _fits(text, room, most):
    return len(text.encode("utf-8", "surrogatepass")) <= most and len(to_wire(quote(text))) <= room


def fit_payload(text, is_whole, room, most):
    """The payload within `most` bytes and `room` bytes on the wire -> (text, is_cut). The largest fields
    are cut first (a dict's members before the dict), never `tool_input`; a payload cut short by
    MAX_STDIN keeps its whole members. It may still not fit (a huge `tool_input`): the service says no."""
    if is_whole and _fits(text, room, most):
        return text, False
    loads, dumps, decode_at = get_codec()
    try:
        value = loads(text) if is_whole else None
    except (ValueError, IndexError, KeyError, RecursionError):
        value = None
    if not isinstance(value, dict):
        value = parse_members(text, decode_at)
    inner, whole = [], []
    for key, item in value.items():
        if key in NEVER_CUT:
            continue
        if isinstance(item, dict):
            inner.extend((len(dumps(sub)), item, name) for name, sub in item.items())
            whole.append((len(dumps(item)), value, key))
        else:
            inner.append((len(dumps(item)), value, key))
    text = dumps(value)
    for group in (inner, whole):
        for size, holder, key in sorted(group, key=lambda found: -found[0]):
            if _fits(text, room, most):
                return text, True
            if size >= CUT_MIN:
                holder[key] = CUT_TEXT % size
                text = dumps(value)
    return text, True


def make_params(args, event_id, payload, env, cwd, timeout_ms, extra=""):
    """`hooks.run`'s v1 params as JSON text (`v` left out: every release takes that), plus `extra` fields."""
    wait = ',"wait":' + quote(args["wait"]) if args.get("wait") else ""
    return ('{"routes":"service","harness":%s,"event":%s,"event_id":"%s"%s,"payload":%s,"env":%s,'
            '"cwd":%s,"timeout_ms":%d%s}') % (quote(args["harness"]), quote(args["event"]), event_id, wait,
                                              quote(payload), env_json(env), quote(cwd), timeout_ms, extra)


def make_extra(wait_ms, budget, is_cut):
    """v2's fields, for a service whose hello lists CAP_SHIM2."""
    return ',"wait_ms":%d,"budget_ms":%d%s' % (max(1, wait_ms), max(1, int(budget * 1000)),
                                                ',"cut":true' if is_cut else "")


# -- the service --------------------------------------------------------------

class Ask:
    """One connection: `service.hello` by its cap, then `hooks.run` by the event's, then `hooks.ack`."""

    def __init__(self, path):
        self.path, self.sock, self.buffer = path, None, b""
        self.caps, self.is_refused, self.errno = (), False, None

    def hello(self, deadline):
        """Did the service answer hello by `deadline`? A hello error is a live service saying no."""
        try:
            import _socket as sockets
        except ImportError:
            import socket as sockets
        self.sock = sockets.socket(sockets.AF_UNIX, sockets.SOCK_STREAM)
        try:
            self.sock.settimeout(max(deadline - time.monotonic(), 0.001))
            # Its folder ours and writable by no one else (`paths.require_private`): /tmp's sweep can free a short
            # socket folder's name for another user, whose listener would get the event and its env.
            folder = os.lstat(os.path.dirname(self.path))
            if folder.st_mode & 0o170022 != 0o040000 or folder.st_uid != os.getuid():
                raise OSError(13, "not this user's private folder")
            self.sock.connect(self.path)
            self.sock.sendall(b'{"jsonrpc":"2.0","id":0,"method":"service.hello",'
                              b'"params":{"client":"hook","client_version":"2","api":1}}\n')
        except OSError as exc:
            self.errno = exc.errno
            return False
        reply = self._read_reply(0, deadline)
        if reply is None:
            return False
        result = reply.get("result")
        if not isinstance(result, dict):
            self.is_refused = True
            return False
        caps = result.get("caps")
        self.caps = tuple(c for c in caps if isinstance(c, str)) if isinstance(caps, list) else ()
        return True

    def run(self, params, deadline, look=None):
        """`hooks.run` -> ("answer", result) | ("error", None) | ("silent", None) | ("tripped", None):
        `look` (asked each WAIT_LOOK_S) says the breaker opened meanwhile."""
        try:
            self.sock.settimeout(max(deadline - time.monotonic(), 0.001))
            self.sock.sendall(to_wire('{"jsonrpc":"2.0","id":1,"method":"hooks.run","params":' + params + "}\n"))
        except OSError:
            return "silent", None
        reply = self._read_reply(1, deadline, look)
        if reply == "tripped":
            return "tripped", None
        if reply is None:
            return "silent", None
        result = reply.get("result")
        return ("answer", result) if isinstance(result, dict) else ("error", None)

    def ack(self, receipt, is_shown):
        """`hooks.ack` for an answer's receipt, after printing it; never waits for a reply."""
        line = '{"jsonrpc":"2.0","id":2,"method":"hooks.ack","params":{"receipt":"%s","shown":%s}}\n' % (
            receipt, "true" if is_shown else "false")
        try:
            self.sock.settimeout(0.2)
            self.sock.sendall(line.encode("ascii"))
        except OSError:
            pass

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass

    def _read_reply(self, want, deadline, look=None):
        while True:
            end = self.buffer.find(b"\n")
            while end >= 0:
                line, self.buffer = self.buffer[:end], self.buffer[end + 1:]
                try:
                    reply = parse(line.decode("utf-8", "replace"))
                except (ValueError, IndexError, KeyError, RecursionError):
                    reply = None
                if isinstance(reply, dict) and reply.get("id") == want:
                    return reply
                end = self.buffer.find(b"\n")
            left = deadline - time.monotonic()
            if left <= 0 or len(self.buffer) > MAX_REPLY:
                return None
            try:
                self.sock.settimeout(min(left, WAIT_LOOK_S) if look is not None else left)
                chunk = self.sock.recv(65536)
            except OSError as exc:
                if look is not None and exc.errno is None and look():
                    return "tripped"
                if exc.errno is None:  # a timeout: `look` said no, or no `look`
                    continue
                return None
            if not chunk:
                return None
            self.buffer += chunk


def is_taken(result):
    """Did the service take the event (an answer, not a refusal)?"""
    return isinstance(result, dict) and "refused" not in result


def _is_receipt(value):
    return isinstance(value, str) and len(value) == 32 and all(c in "0123456789abcdef" for c in value)


def get_runner(entry):
    runner = entry.get("runner")
    if isinstance(runner, list) and runner and all(isinstance(part, str) for part in runner):
        return runner
    return None


def run_runner(argv, params, deadline):
    """The CLI's runner in-line (start events on a dead socket): params on stdin, an answer on stdout."""
    import subprocess

    try:
        done = subprocess.run(argv, input=to_wire(params + "\n"), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=max(deadline - time.monotonic(), 0.01))
        answer = parse(done.stdout.decode("utf-8", "replace").strip())
    except (OSError, ValueError, IndexError, KeyError, RecursionError, subprocess.SubprocessError):
        return None
    return answer if is_taken(answer) else None


def _claim_spawn(folder):
    """At most one runner per RUNNER_EVERY_S per machine: an O_EXCL marker, made again once older."""
    marker = os.path.join(folder, "hooks-runner.spawn")
    for _ in range(2):
        try:
            os.close(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            return True
        except FileExistsError:
            try:
                age = time.time() - os.stat(marker).st_mtime
            except OSError:
                continue
            if -RUNNER_EVERY_S < age < RUNNER_EVERY_S:
                return False
            try:
                os.unlink(marker)
            except OSError:
                return False
        except OSError:
            return False
    return False


def start_runner(argv, folder, request):
    """The runner detached (its own session, no stdout of ours): it starts the service or trips the
    breaker (`"recover": true`), and never runs the event (it has no harness above it)."""
    if not _claim_spawn(folder):
        return
    import subprocess

    try:
        child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True, close_fds=True)
        child.stdin.write(to_wire(request + "\n"))
        child.stdin.close()
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def write_queue(folder, event_id, args, payload, is_whole, env, cwd):
    """The event as a v1 queue file for the next service (DESIGN §5), written whole, within MAX_QUEUE_ITEM
    and while fewer than MAX_QUEUE_FILES wait. Only into a machine folder already there: a folder this made could
    be claimed by another clone's service, which would then run the event."""
    try:
        if len(os.listdir(folder)) >= MAX_QUEUE_FILES:
            return
    except OSError:
        pass
    head = '{"v":1,"id":"%s","routes":"service","harness":%s,"event":%s,"payload":' % (
        event_id, quote(args["harness"]), quote(args["event"]))
    tail = ',"env":%s,"cwd":%s,"at":%r}' % (env_json(queue_env(env)), quote(cwd), time.time())
    room = MAX_QUEUE_ITEM - len(to_wire(head + tail)) - 64
    payload, _ = fit_payload(payload, is_whole, room, min(room, MAX_PAYLOAD_V1))
    data = to_wire(head + quote(payload) + tail)
    if len(data) > MAX_QUEUE_ITEM:
        return
    temporary = os.path.join(folder, ".%s.%d.tmp" % (event_id, os.getpid()))
    try:
        try:
            os.mkdir(folder, 0o700)
        except FileExistsError:
            pass
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            while data:
                data = data[os.write(fd, data):]
        finally:
            os.close(fd)
        os.rename(temporary, os.path.join(folder, event_id + ".json"))
    except OSError:
        try:
            os.unlink(temporary)
        except OSError:
            pass


def _write_all(fd, text):
    """Did all of `text` reach `fd`?"""
    if not isinstance(text, str) or not text:
        return True
    try:
        data = text.encode("utf-8", "surrogateescape")
    except UnicodeEncodeError:
        data = text.encode("utf-8", "replace")
    try:
        while data:
            data = data[os.write(fd, data):]
    except OSError:
        return False
    return True


def emit(answer):
    """Print an answer's stdout and stderr -> (its exit code (0 when it names none), was it all printed)."""
    is_shown = _write_all(1, answer.get("stdout"))
    is_shown = _write_all(2, answer.get("stderr")) and is_shown
    code = answer.get("exit_code")
    return (code if isinstance(code, int) and not isinstance(code, bool) and 0 <= code < 256 else 0), is_shown


def finish(ask, answer, is_shim2):
    """Print a taken answer, then ack its receipt (a CAP_SHIM2 service's) -> its exit code."""
    code, is_shown = emit(answer)
    if is_shim2 and _is_receipt(answer.get("receipt")):
        ask.ack(answer["receipt"], is_shown)
    ask.close()
    return code


# -- one event ---------------------------------------------------------------

class Event:
    """What one call knows: its args, deadlines, folder, entry, payload and the session's env."""

    def __init__(self, args, environ, started):
        self.args, self.started = args, started
        self.budget = budget_s(args["harness"], args["event"], args["timeout"], environ)
        self.kind = get_kind(args["event"])
        self.end = started + self.budget - MARGIN_S
        self.folder = machine_dir(service_root(), started + min(BAKED_CAPS_MS[self.kind] / 1000.0, self.budget))
        self.entry = load_entry(self.folder) if self.folder else {}
        self.caps = get_caps(self.entry, self.budget)
        self.payload, self.is_whole = read_stdin(started + self.caps[self.kind])
        if self.folder and not self.entry and sys.platform != "darwin":
            # No service had made it: a clone's may have claimed it while stdin was read, so look again.
            self.folder = machine_dir(service_root(), started)
            if self.folder and not os.path.isdir(self.folder):
                self.folder = None  # no folder: no service of ours, and a clone may claim it before we connect
            self.entry = load_entry(self.folder) if self.folder else {}
            self.caps = get_caps(self.entry, self.budget)
        try:
            self.cwd = os.getcwd()
        except OSError:
            self.cwd = "/"
        self.env = pick_env(environ)

    def get_socket(self):
        path = self.entry.get("socket")
        return path if isinstance(path, str) else socket_in(self.folder)

    def make_params(self, event_id, ask, wait_ms, timeout_ms=None):
        """This event's params for `ask`'s service: v2's fields only when its hello listed CAP_SHIM2."""
        is_shim2 = CAP_SHIM2 in ask.caps
        rest = make_params(self.args, event_id, "", self.env, self.cwd, 0, make_extra(0, self.budget, True))
        room = MAX_LINE - len(to_wire(rest))
        payload, is_cut = fit_payload(self.payload, self.is_whole, room,
                                      MAX_PAYLOAD_SHIM2 if is_shim2 else MAX_PAYLOAD_V1)
        if timeout_ms is None:
            timeout_ms = max(1, min(int((self.end - time.monotonic()) * 1000), MAX_WAIT_MS))
        extra = make_extra(min(wait_ms, timeout_ms), self.budget, is_cut) if is_shim2 else ""
        return make_params(self.args, event_id, payload, self.env, self.cwd, timeout_ms, extra)

    def make_recover(self):
        """The detached runner's request: v1-shaped (so an older runner reads it), no event, env or folder in it, so
        it always fits a pipe's buffer (16 KiB on a Mac) and writing it never waits on the runner."""
        args = {"harness": self.args["harness"], "event": RECOVER_EVENT}
        return make_params(args, os.urandom(16).hex(), "{}", {}, "/", 2000, ',"recover":true')


def run_once(event):
    """Any event but a wait: one ask, within its kind's cap."""
    tripped = is_tripped(event.entry)
    cap = event.caps["tripped"] if tripped else event.caps[event.kind]
    call_end = event.started + cap - MISS_TAIL_S
    hello_end = event.started + min(event.caps["hello"], cap) - MISS_TAIL_S
    if time.monotonic() >= call_end:
        return 0
    event_id = os.urandom(16).hex()
    ask = Ask(event.get_socket())
    if ask.hello(hello_end):
        is_shim2 = CAP_SHIM2 in ask.caps
        params = event.make_params(event_id, ask, int((call_end - time.monotonic()) * 1000))
        state, answer = ask.run(params, call_end)
        if state == "answer" and is_taken(answer):
            return finish(ask, answer, is_shim2)
        ask.close()  # a refusal or an error: a live service said no; no answer by the cap: it has the event
        return 0
    ask.close()
    if ask.is_refused:
        return 0
    return handle_miss(event, event_id, tripped, ask.errno, call_end)


def handle_miss(event, event_id, tripped, errno, call_end):
    """No hello by `call_end` (the cap less MISS_TAIL_S): the event is queued unless it is a tool gate, then
    the runner starts (detached; in-line for a start event on a dead socket)."""
    import errno as errnos

    runner = get_runner(event.entry)
    is_dead = errno in (errnos.ENOENT, errnos.ECONNREFUSED)
    if runner and not tripped and event.kind == "start" and is_dead and call_end - time.monotonic() >= RUNNER_MIN_S:
        timeout_ms = max(1, min(int((event.end - time.monotonic()) * 1000), MAX_WAIT_MS))
        payload, _ = fit_payload(event.payload, event.is_whole, MAX_LINE, MAX_PAYLOAD_V1)
        params = make_params(event.args, event_id, payload, event.env, event.cwd, timeout_ms)
        answer = run_runner(runner, params, call_end)
        if answer is not None:
            return emit(answer)[0]
        runner = None
    if event.kind not in NO_QUEUE_KINDS:
        queue = event.entry.get("queue")
        queue = queue if isinstance(queue, str) else os.path.join(event.folder, "hooks-queue")
        write_queue(queue, event_id, event.args, event.payload, event.is_whole, event.env, event.cwd)
    if runner:
        start_runner(runner, event.folder, event.make_recover())
    return 0


def _is_tripped_now(folder):
    return is_tripped(load_entry(folder))


def _sleep_until(until, folder):
    """Sleep to `until`, looking at the entry each WAIT_LOOK_S -> did the breaker open?"""
    while True:
        left = until - time.monotonic()
        if left <= 0:
            return False
        time.sleep(min(left, WAIT_LOOK_S))
        if _is_tripped_now(folder):
            return True


def make_look(event):
    """A held slice's `look`: the breaker opened, or WAIT_HELLO_MISSES fresh hellos in a row went unanswered (a
    service frozen mid-slice ends the wait as one frozen before it does)."""
    state = {"next": time.monotonic() + WAIT_PROBE_S, "misses": 0}

    def look():
        if _is_tripped_now(event.folder):
            return True
        began = time.monotonic()
        if began < state["next"]:
            return False
        state["next"] = began + WAIT_PROBE_S
        probe = Ask(event.get_socket())
        is_heard = probe.hello(began + event.caps["hello"]) or probe.is_refused
        probe.close()
        state["misses"] = 0 if is_heard else state["misses"] + 1
        return state["misses"] >= WAIT_HELLO_MISSES

    return look


def run_wait(event):
    """`--wait reads`: ask in slices until an answer, a refusal, the breaker, the budget, WAIT_MISS_LIMIT_S of misses
    in a row, or (a BLOCKING_HOLDS harness only) WAIT_HELLO_MISSES missed hellos. Never starts the runner and never
    queues."""
    folder, misses_since, backoff, next_at, hello_misses = event.folder, None, 0, event.started, 0
    is_blocking = event.args["harness"] in BLOCKING_HOLDS
    while True:
        if time.monotonic() >= event.end:
            return 0
        if next_at > time.monotonic() and _sleep_until(min(next_at, event.end), folder):
            return 0
        entry = load_entry(folder)
        if is_tripped(entry):
            return 0
        event.entry, event.caps = entry, get_caps(entry, event.budget)
        began = time.monotonic()
        slice_ms = max(1, min(int((event.end - began) * 1000), MAX_WAIT_MS))
        ask = Ask(event.get_socket())
        state, answer = "silent", None
        if ask.hello(began + event.caps["hello"]):
            hello_misses = 0
            params = event.make_params(os.urandom(16).hex(), ask, slice_ms, slice_ms)
            look = make_look(event) if is_blocking else (lambda: _is_tripped_now(folder))
            state, answer = ask.run(params, began + slice_ms / 1000.0 + WAIT_SLICE_GRACE_S, look=look)
        elif ask.is_refused:
            state = "error"
        else:
            hello_misses += 1
        is_shim2 = CAP_SHIM2 in ask.caps
        if state == "answer" and is_taken(answer) and not answer.get("timed_out"):
            return finish(ask, answer, is_shim2)
        ask.close()
        if state in ("error", "tripped") or (state == "answer" and not is_taken(answer)):
            return 0
        if state == "answer":  # held: the service said `timed_out`
            misses_since, backoff = None, 0
            again = answer.get("again_ms") if is_shim2 else None
            again = again / 1000.0 if isinstance(again, int) and not isinstance(again, bool) else WAIT_AGAIN_S
            next_at = began + min(max(again, WAIT_AGAIN_S), WAIT_AGAIN_MAX_S)
            continue
        misses_since = began if misses_since is None else misses_since
        if (is_blocking and hello_misses >= WAIT_HELLO_MISSES) or time.monotonic() - misses_since >= WAIT_MISS_LIMIT_S:
            return 0
        next_at = time.monotonic() + WAIT_BACKOFF_S[min(backoff, len(WAIT_BACKOFF_S) - 1)]
        backoff += 1


def main(argv, environ, started=None):
    started = time.monotonic() if started is None else started
    args = parse_args(argv)
    if args is None or os.name != "posix":
        return 0
    event = Event(args, environ, started)
    if event.folder is None:
        return 0
    if args.get("wait") == "reads":
        return 0 if is_tripped(event.entry) else run_wait(event)
    return run_once(event)


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:], os.environ, STARTED)
    except Exception:  # noqa: BLE001 -- a broken shim never blocks the agent
        code = 0
    sys.exit(code)
