"""Which key an agent's tap uploads with, for hooks that cannot import `probe`.

Stdlib only, loaded by explicit path. The tap's order (`tap/config.py` `load_token`), as the CLI's
`probe.shared.setup_state.capture_credentials.resolved_capture_credential` restates it: the token variable, the
machine key, the paired `.token`, the CLI config's capture key. `tests/test_hook_capture_token.py` runs both on
the same homes so they cannot drift.
"""

from __future__ import annotations

import hashlib
import json
import os
from typing import Any, Mapping

#: The tap's kept verdict on "may the machine key replace this agent's `.token`?" (`tap/machine_key.py`).
OWNER_FILENAME = ".machine_key_owner"
MACHINE_VERDICT = "machine"
#: How the CLI config marks its `token` as the machine key (`probe.sdk.settings.machine_key`, restated).
TOKEN_KIND_KEY = "token_kind"
TOKEN_SHA256_KEY = "token_sha256"
MACHINE_TOKEN_KIND = "machine"
#: Probe's own server under every name (`settings.hosted.HOSTED_API_URLS`, restated: the hooks cannot import it).
HOSTED_SERVERS = ("https://api.prbe.ai", "https://api.research.prbe.ai", "https://api.platform.prbe.ai")


def load_capture_token(
    capture: Any, cli_config: Mapping[str, Any], env: Mapping[str, str] | None = None, *, source: str
) -> str:
    """The key `source`'s tap uploads with (`capture`: its `_harness_registry.Capture` row), or "".

    Its token variable, else the CLI config's machine key where the tap sends it (`_load_machine_key`), else its
    tap folder's `.token`, else (only the harness that key was minted for, `cli_token_fallback`) the CLI config's
    `ingest_token`. "" with no address to send it to (`PROBE_BASE_URL`, the tap folder's `.config`, the CLI
    config's `base_url`), where the CLI resolves no credential either.
    `cli_config` is the CLI config's active context (`_telemetry_core.read_cli_config`)."""
    values = os.environ if env is None else env
    state_dir = str(capture.state_dir(values))
    paired, is_unreadable = _read_paired(state_dir)
    token = (values.get(capture.token_env) or "").strip()
    if not token and not is_unreadable:
        token = _load_machine_key(source, state_dir, cli_config, values, paired) or ""
    if not token:
        token = paired
    if not token and capture.cli_token_fallback:
        token = str(cli_config.get("ingest_token") or "").strip()
    address = _find_address(state_dir, cli_config, values)
    return token if token and address and _load_machine_slot().can_send_key(token, address, cli_config) else ""


def _read_paired(state_dir: str) -> tuple[str, bool]:
    """The tap folder's `.token` ("" for none or blank), and is there one this process cannot read?"""
    try:
        with open(os.path.join(state_dir, ".token"), encoding="utf-8") as handle:
            return handle.read().strip(), False
    except FileNotFoundError:
        return "", False
    except OSError:
        return "", True


def _load_machine_key(
    source: str, state_dir: str, cli_config: Mapping[str, Any], env: Mapping[str, str], paired: str
) -> str | None:
    """The CLI config's machine key when the tap uploads with it (`tap/machine_key.py` `load_usable_machine_key`,
    never asking the server): marked as the machine key, for the tap's own server (D26), the agent's capture
    installed and not switched off here (D16), and beside a paired `.token` only once the tap kept the server's
    "machine" verdict for that pair (D17)."""
    token = cli_config.get("token")
    if not isinstance(token, str) or not token.strip():
        return None
    token = token.strip()
    if cli_config.get(TOKEN_KIND_KEY) != MACHINE_TOKEN_KIND or cli_config.get(TOKEN_SHA256_KEY) != _fingerprint(token):
        return None
    if not os.path.isdir(state_dir) or os.path.exists(os.path.join(state_dir, ".disabled")):
        return None
    home = cli_config.get("base_url")
    if not isinstance(home, str) or not home.strip():
        return None
    url = (env.get("PROBE_BASE_URL") or "").strip()
    if not url and paired:  # the pairing's pinned host applies only beside its `.token`
        pinned = _read_json(os.path.join(state_dir, ".config")).get("api_base_url")
        url = pinned.strip() if isinstance(pinned, str) else ""  # the tap reads only a string (`config.py` api_base_url)
    if not is_same_server(url or home, home):
        return None
    if not paired or paired == token:
        return token
    record = _read_json(os.path.join(state_dir, OWNER_FILENAME))
    is_kept = (record.get("verdict") == MACHINE_VERDICT and record.get("source") == source
               and record.get("machine_key") == _fingerprint(token) and record.get("paired_key") == _fingerprint(paired))
    return token if is_kept else None


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


def _read_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _find_address(state_dir: str, cli_config: Mapping[str, Any], env: Mapping[str, str]) -> str:
    """The address the CLI reads for an upload (`resolved_capture_credential`), "" for none."""
    plugin_config = _read_json(os.path.join(state_dir, ".config"))
    addresses = (env.get("PROBE_BASE_URL"), plugin_config.get("api_base_url"), cli_config.get("base_url"))
    return next((text for text in (str(address or "").strip().rstrip("/") for address in addresses) if text), "")


def _load_machine_slot():
    """`_machine_slot.py` beside this file, by explicit path as this one is loaded."""
    import importlib.util
    import sys

    key = "_probe_hooks._machine_slot"
    if key not in sys.modules:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_machine_slot.py")
        spec = importlib.util.spec_from_file_location(key, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[key] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(key, None)
            raise
    return sys.modules[key]


def normalize_server(url: "str | None") -> str:
    """A server URL as two compare (`settings.normalize_endpoint`, restated: the hooks
    cannot import it): no trailing slash, scheme and host lower case, https's `:443` dropped."""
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


def is_same_server(first: "str | None", second: "str | None") -> bool:
    """Do two server URLs name one service (`settings.hosted.is_same_service`, restated): equal as
    `normalize_server` spells them, or both Probe's own server under any of its names."""
    first, second = normalize_server(first), normalize_server(second)
    return first == second or (first in HOSTED_SERVERS and second in HOSTED_SERVERS)
