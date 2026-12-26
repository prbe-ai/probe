"""Which keys in a Probe config this computer may read (F1 D22, D30): the reader rules and the shared-home test.

STDLIB ONLY and no `probe` imports: the tap, the hooks, pi and the launcher copy this file (PR4, parity tests).
Rules and the honest limit: DESIGN.md in this folder.
"""

from __future__ import annotations

import enum
import hashlib
import json
import os
import re
import stat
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


def _read_device_file(path: Path) -> dict:
    """One device file as a dict, `{}` for anything else: no symlinks, regular files only, bounded read."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return {}
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return {}
        raw = os.read(fd, _MAX_DEVICE_FILE_BYTES)
    except OSError:
        return {}
    finally:
        os.close(fd)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}
