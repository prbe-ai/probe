"""Which keys in a Probe config this computer may read (F1 D22, D30), and which server each may go to.

STDLIB ONLY and no `probe` imports: the tap, the hooks, pi and the launcher copy this file (PR4, parity tests).
Rules and the honest limit: DESIGN.md in this folder.
"""

from __future__ import annotations

import base64
import enum
import hashlib
import json
import os
import re
import stat
import time
import unicodedata
from collections.abc import Mapping
from pathlib import Path

#: Context key: `{<device_instance_id>: {<SLOT_FIELDS>}}`, one key slot per computer on a shared home.
MACHINES_KEY = "machines"
#: Context key: the computer the top-level `token` belongs to (absent: not yet known, D23).
TOKEN_DEVICE_KEY = "token_device"
TOKEN_KEY = "token"
BASE_URL_KEY = "base_url"
MCP_TOKEN_KEY = "mcp_token"
#: `{"fingerprint", "base_url"}` of an `mcp_token` a person saved (`probe mcp token set`): which one, and its server.
PERSON_MCP_TOKEN_KEY = "mcp_token_person"
#: Probe's own server under every name (`settings.hosted.HOSTED_API_URLS`, restated: no `probe` imports here). The
#: first is a context's server when it names none.
HOSTED_SERVERS = ("https://api.prbe.ai", "https://api.research.prbe.ai", "https://api.platform.prbe.ai")
#: How a key minted by a self-hosted server ends, after its hex. "-" ends the word every secret scrubber matches, so
#: each still hides the whole secret (DESIGN.md, "A key goes home").
SELF_HOSTED_TAG = "-selfhosted"
_RUN_TOKEN_PREFIX = "probe_run_"
#: Every context field that holds a key a request can carry.
KEY_FIELDS = (TOKEN_KEY, MCP_TOKEN_KEY, "service_token", "ingest_token", "companion_token")
#: Every variable that hands a process a key (`service_api/env.py` CREDENTIAL_ENV, restated: no `probe` imports here),
#: but PROBE_RUN_TOKEN: a stale one is ignored, which `settings.read_env_token` tells.
KEY_VARIABLES = ("PROBE_TOKEN", "PROBE_MCP_TOKEN", "PROBE_SERVICE_TOKEN", "PROBE_INGEST_TOKEN", "PROBE_HMAC_SECRET")
#: What each self-hosted server said it is, beside the machine id (`sdk/settings/deployment`, which writes it).
DEPLOYMENTS_FILENAME = "deployments.json"
#: The document's `operator` for one (`contracts/probe_contracts/deployment` `Operator`).
SELF_HOSTED_OPERATOR = "self_hosted"
#: 16 servers' answers, 64 KiB at most each.
_MAX_DEPLOYMENTS_BYTES = 2 * 1024 * 1024
#: The sign-in waiting for its browser approval (the launcher's `sign-in.js` PENDING_NAME; never moved by XDG), and how
#: long after its end an approval still counts (`cli/install/attempt/pending.py` APPROVED_GRACE_S).
_WAITING_SIGN_IN = (".local", "state", "probe", "agent-install", "sign-in.json")
_WAITING_GRACE_S = 600
#: The record may carry a company's whole CA file.
_MAX_SIGN_IN_BYTES = 2 * 1024 * 1024
#: Our domains: a self-hosted key goes to no host of theirs.
_OUR_DOMAINS = ("prbe.ai", "useprobe.ai")
#: The dots a sender reads as "." (UTS #46): `api。prbe。ai` is sent to `api.prbe.ai`.
_UNICODE_DOTS = str.maketrans({"\u3002": ".", "\uff0e": ".", "\uff61": "."})
#: What a slot holds: the key and the records tied to that one key. Everything else in a context is shared.
SLOT_FIELDS = (
    TOKEN_KEY,
    "token_kind",
    "token_sha256",
    "machine_key_daemon",
    "machine_key_refused",
    "machine_key_done",
    "machine_key_restart",
    "identity",
)
#: `sdk/settings/machine_key.py`'s mark: `token_kind` is this and `token_sha256` is the key's fingerprint.
MACHINE_TOKEN_KIND = "machine"
_FINGERPRINT_HEX_LEN = 16
#: A namespaced device file (`device_identity._namespaced`): `<stem>-<12 hex>.json`.
_SIBLING_RE = re.compile(r"-[0-9a-f]{12}$")
_MAX_DEVICE_FILES = 64
_MAX_DEVICE_FILE_BYTES = 64 * 1024


class KeyPlace(str, enum.Enum):
    """Where this computer's key sits in one context."""

    SLOT = "slot"
    TOP_LEVEL = "top_level"
    NONE = "none"


def is_machine_marked(context: Mapping) -> bool:
    """Is the context's top-level `token` marked as a machine key (its kind and its own fingerprint)?"""
    token = context.get(TOKEN_KEY)
    if not isinstance(token, str) or not token.strip():
        return False
    return context.get("token_kind") == MACHINE_TOKEN_KIND and context.get("token_sha256") == _get_fingerprint(token)


def get_slot(context: Mapping, device_id: str | None) -> dict | None:
    """This computer's slot when it holds a key, else None."""
    machines = context.get(MACHINES_KEY)
    slot = machines.get(device_id) if device_id and isinstance(machines, Mapping) else None
    return dict(slot) if isinstance(slot, Mapping) and _has_token(slot) else None


def find_key_place(context: Mapping, device_id: str | None) -> KeyPlace:
    """The reader rule: this id's slot; else the top-level key when it is not machine-marked (a legacy `api` key,
    shared), or its `token_device` is absent or this id; else none (this computer is not signed in)."""
    if get_slot(context, device_id) is not None:
        return KeyPlace.SLOT
    if not _has_token(context):
        return KeyPlace.NONE
    owner = context.get(TOKEN_DEVICE_KEY)
    if not is_machine_marked(context) or not owner or owner == device_id:
        return KeyPlace.TOP_LEVEL
    return KeyPlace.NONE


def pick_machine_credentials(context: Mapping, device_id: str | None) -> dict:
    """The context as this computer reads it: its own key and that key's records (`SLOT_FIELDS`), the shared rest.
    No other computer's slot is in it."""
    shared = {key: value for key, value in context.items() if key != MACHINES_KEY}
    place = find_key_place(context, device_id)
    if place is KeyPlace.TOP_LEVEL:
        return shared
    for field in SLOT_FIELDS:
        shared.pop(field, None)
    if place is KeyPlace.SLOT:  # only the slot's own fields: a stray `base_url` in a slot never redirects a key
        slot = get_slot(context, device_id) or {}
        shared.update({field: slot[field] for field in SLOT_FIELDS if field in slot})
    return shared


def get_person_token_server(context: Mapping) -> str | None:
    """The server a person saved the context's `mcp_token` for; None for a token a sign-in saved, or from before the
    mark, which has no server but the context's."""
    token, mark = context.get(MCP_TOKEN_KEY), context.get(PERSON_MCP_TOKEN_KEY)
    if not isinstance(token, str) or not token.strip() or not isinstance(mark, Mapping):
        return None
    server = mark.get("base_url")
    is_saved = mark.get("fingerprint") == _get_fingerprint(token) and isinstance(server, str) and server.strip()
    return server if is_saved else None


def drop_moved_mcp_token(context: Mapping) -> dict:
    """The context without an `mcp_token` saved for another server than the one the context names now (its server
    changed with no sign-in): every reader sends the token to the context's server. The file keeps it."""
    server, home = get_person_token_server(context), context.get(BASE_URL_KEY)
    if server is None or is_same_server(server, home if isinstance(home, str) and home else HOSTED_SERVERS[0]):
        return dict(context)
    return {key: value for key, value in context.items() if key != MCP_TOKEN_KEY}


def normalize_server(url: str | None) -> str:
    """A server URL as two compare (`settings.normalize_endpoint`, restated): no trailing slash, scheme and host lower
    case, https's `:443` dropped."""
    from urllib.parse import urlsplit, urlunsplit

    text = (url or "").strip().rstrip("/")
    try:
        parts = urlsplit(text)
    except ValueError:
        return text
    if not parts.scheme or not parts.netloc:
        return text
    userinfo, at, hostport = parts.netloc.rpartition("@")
    hostport = hostport.lower()
    if parts.scheme.lower() == "https" and hostport.endswith(":443"):
        hostport = hostport[: -len(":443")]
    return urlunsplit((parts.scheme.lower(), userinfo + at + hostport, parts.path.rstrip("/"), parts.query,
                       parts.fragment))


def is_same_server(first: str | None, second: str | None) -> bool:
    """Do two server URLs name one service (`settings.hosted.is_same_service`, restated)?"""
    first, second = normalize_server(first), normalize_server(second)
    return first == second or (first in HOSTED_SERVERS and second in HOSTED_SERVERS)


def is_our_address(url: object) -> bool:
    """Is `url` on one of our own hosts, whatever its scheme, port, path or spelling? Only ever refuses a key; to
    send one, `settings.hosted.is_hosted_api` is the strict test."""
    from urllib.parse import urlsplit

    if not isinstance(url, str) or not url.strip():
        return False
    text = url.strip()
    try:
        host = urlsplit(text if "://" in text else "//" + text).hostname or ""
    except ValueError:
        return False
    host = unicodedata.normalize("NFKC", host).translate(_UNICODE_DOTS).lower().rstrip(".")
    return any(host == domain or host.endswith("." + domain) for domain in _OUR_DOMAINS)


def is_self_hosted_key(key: object) -> bool:
    """Did a self-hosted server mint `key`: by its tag, or for a run's own key by the server it names (`iss`)?"""
    if not isinstance(key, str):
        return False
    key = key.strip()
    if key.startswith(_RUN_TOKEN_PREFIX):
        issuer = _get_run_token_issuer(key)
        return "://" in issuer and not is_our_address(issuer)
    return key.endswith(SELF_HOSTED_TAG)


def is_known_self_hosted(server: object) -> bool:
    """Did `server` say it is self-hosted when a command last asked it? No request. False for ours, for a proxy before
    ours, and for one never asked."""
    if not isinstance(server, str) or not server.strip() or is_our_address(server):
        return False
    try:
        path = _load_device_identity().get_device_file(Path.home()).parent / DEPLOYMENTS_FILENAME
        servers = _read_device_file(path, _MAX_DEPLOYMENTS_BYTES).get("servers")
        document = servers[normalize_server(server)]["document"]
        return document["operator"] == SELF_HOSTED_OPERATOR
    except (OSError, RuntimeError, ImportError, KeyError, TypeError):
        return False


def has_any_key(context: Mapping, environ: Mapping) -> bool:
    """Does this context, or a variable, hold a key? With no server named beside it, it is one of ours."""
    return (any(context.get(field) for field in (*KEY_FIELDS, "hmac_secret", MACHINES_KEY))
            or any((environ.get(name) or "").strip() for name in KEY_VARIABLES))


def load_waiting_server(*, has_account: bool) -> str | None:
    """The self-hosted server the last sign-in on this computer was for; None for one of ours. With no account here it is
    the server until one is saved, even past a denied or given-up approval: the computer is still theirs. Beside an
    account (`has_account`), only while the approval may still come."""
    try:
        waiting = _read_device_file(Path.home().joinpath(*_WAITING_SIGN_IN), _MAX_SIGN_IN_BYTES)
        server, ends_at = waiting.get("base_url"), waiting.get("expires_at")
        if not isinstance(server, str) or not server.startswith(("https://", "http://")) or is_our_address(server):
            return None
        return server.rstrip("/") if not has_account or ends_at + _WAITING_GRACE_S > time.time() else None
    except (RuntimeError, TypeError):  # no home folder; no `expires_at`
        return None


def can_send_key(key: object, server: object, context: Mapping | None = None) -> bool:
    """May `key` go to `server`? Not a self-hosted key to one of our addresses: one that says so itself, or one saved in
    `context` for a server that said it is self-hosted. Nor a hosted key saved in `context` to a server that said so. A
    hosted key goes to any other address the person typed, and one saved beside a proxy's address still goes to ours."""
    if not isinstance(key, str) or not key.strip():
        return True
    is_ours = is_our_address(server)
    if is_self_hosted_key(key):
        return not is_ours
    saved = [value.strip() for value in map((context or {}).get, KEY_FIELDS) if isinstance(value, str)]
    if key.strip() not in saved:
        return True
    is_home_self_hosted = is_known_self_hosted((context or {}).get(BASE_URL_KEY))
    return not is_home_self_hosted if is_ours else is_home_self_hosted or not is_known_self_hosted(server)


def drop_foreign_keys(context: Mapping, server: object = None) -> dict:
    """The context without the keys that may not go to `server` (default: its own address, ours when it names none)."""
    home = context.get(BASE_URL_KEY)
    server = server or (home if isinstance(home, str) and home.strip() else HOSTED_SERVERS[0])
    return {key: value for key, value in context.items()
            if key not in KEY_FIELDS or can_send_key(value, server, context)}


def has_other_machine_key(context: Mapping, device_id: str | None) -> bool:
    """Does the context hold a key this computer does not read (another computer's slot or top-level key)?"""
    machines = context.get(MACHINES_KEY)
    if isinstance(machines, Mapping) and any(
        name != device_id and isinstance(slot, Mapping) and _has_token(slot) for name, slot in machines.items()
    ):
        return True
    return _has_token(context) and find_key_place(context, device_id) is not KeyPlace.TOP_LEVEL


def is_shared_home(device_file: Path, device_id: str | None) -> bool:
    """Does the device file, or a namespaced sibling of it, show another machine on this home? Another id written
    by another machine (its `machine` witness, else its `home` where either file has no witness)."""
    records = [_read_device_file(path) for path in _list_device_files(device_file)]
    ours = next((record for record in records if record.get("device_instance_id") == device_id), {})
    for record in records:
        found = record.get("device_instance_id")
        if not isinstance(found, str) or not found or found == device_id:
            continue
        if not ours:
            return True
        if record.get("machine") and ours.get("machine"):
            if record.get("machine") != ours.get("machine"):
                return True
        elif record.get("home") != ours.get("home"):
            return True
    return False


def _get_run_token_issuer(token: str) -> str:
    """The server a run's own key says it is from (its `iss`), "" when it says none. Read, never trusted to grant."""
    parts = token[len(_RUN_TOKEN_PREFIX):].split(".")
    if len(parts) != 3:
        return ""
    try:
        claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
    except (ValueError, RecursionError):
        return ""
    issuer = claims.get("iss") if isinstance(claims, dict) else None
    return issuer if isinstance(issuer, str) else ""


def _get_fingerprint(token: str) -> str:
    return hashlib.sha256(token.strip().encode("utf-8")).hexdigest()[:_FINGERPRINT_HEX_LEN]


def _has_token(context: Mapping) -> bool:
    token = context.get(TOKEN_KEY)
    return isinstance(token, str) and bool(token.strip())


def _list_device_files(device_file: Path) -> list[Path]:
    """The device file and its namespaced siblings (bounded: peers on a shared home can add names)."""
    found = [device_file]
    try:
        with os.scandir(device_file.parent) as entries:
            for entry in entries:
                if len(found) >= _MAX_DEVICE_FILES:
                    break
                name = Path(entry.name)
                if (name.suffix == device_file.suffix and name.stem.startswith(device_file.stem)
                        and _SIBLING_RE.fullmatch(name.stem[len(device_file.stem):])):
                    found.append(device_file.parent / entry.name)
    except OSError:
        pass
    return found


def _load_device_identity():
    """`device_identity.py` beside this file: `_device_identity.py`, loaded by explicit path, beside the hooks' copy."""
    try:
        from . import device_identity
    except ImportError:
        import importlib.util
        import sys

        name = "_probe_hooks._device_identity"
        if name in sys.modules:
            return sys.modules[name]
        spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name("_device_identity.py"))
        device_identity = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(device_identity)
        sys.modules[name] = device_identity
    return device_identity


def _read_device_file(path: Path, max_bytes: int = _MAX_DEVICE_FILE_BYTES) -> dict:
    """One device file as a dict, `{}` for anything else: no symlinks, regular files only, bounded read."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return {}
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return {}
        raw = os.read(fd, max_bytes)
    except OSError:
        return {}
    finally:
        os.close(fd)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}
