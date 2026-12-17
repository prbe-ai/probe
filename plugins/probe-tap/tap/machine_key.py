"""The machine key on the transcript doors: when the tap uploads with it instead of a paired `.token`.

Stdlib only. One-machine-key plan D16, D17, D26; the config mark it reads: agent/src/probe/sdk/settings/DESIGN.md.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import quote

from tap import config as cfg

log = logging.getLogger("probe-research-tap.machine_key")

#: `probe.foundation.key_limit` (twin). Only the machine key goes with the `daemon` limit and this machine's id
#: (PR3: an `api` key under a limit is not the daemon, and only an upload naming the key's own machine retires
#: the old capture keys, D19). A `.token`, `ingest_token` or an env key goes alone, as before.
KEY_LIMIT_HEADER = "X-Probe-Key-Limit"
DAEMON_KEY_LIMIT = "daemon"
READ_KEY_LIMIT = "read"
PAT_PREFIX = "probe_pat_"

#: The CLI config's mark of a machine key (`probe.sdk.settings.machine_key`, twin; tests pin the two).
TOKEN_KIND_KEY = "token_kind"
TOKEN_SHA256_KEY = "token_sha256"
MACHINE_TOKEN_KIND = "machine"

#: The verdict on "may the machine key replace this agent's `.token`?" (D16, D17), kept per key pair.
OWNER_FILENAME = ".machine_key_owner"
OWNER_NONE, OWNER_SAME, OWNER_OTHER = "none", "same", "other"
VERDICT_MACHINE, VERDICT_TOKEN = "machine", "token"
#: How long a "keep the `.token`" or an unanswered question waits before it is asked again.
OWNER_RETRY_SECONDS = 600.0
OWNER_TIMEOUT_SECONDS = 5.0
SETTING_PATH = "/v1/client-installations/current/capture/{source}"
ME_PATH = "/v1/me"
#: A session id the receipts door takes and no session has: the API's `valid_session_id` and the engine's `UUID()`
#: (`engine/sessions/receipts.py`: anything else is a 422, which the API answers as a 503). The nil UUID names no
#: session, so the engine answers `state: absent` with the key's own team (`customer_id`).
TEAM_CHECK_SESSION_ID = "00000000-0000-0000-0000-000000000000"
RECEIPTS_PATH = "/ingest/v1/sessions/{source}/" + TEAM_CHECK_SESSION_ID + "/receipts"
DEVICE_HEADER = "X-Probe-Device"


def _get_fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


def _load_marked_token(context: dict) -> str | None:
    """The context's `token` when it is marked as the machine key, else None (wherever it may go)."""
    token = context.get("token")
    if not isinstance(token, str) or not token.strip():
        return None
    token = token.strip()
    if context.get(TOKEN_KIND_KEY) != MACHINE_TOKEN_KIND or context.get(TOKEN_SHA256_KEY) != _get_fingerprint(token):
        return None
    return token


def has_machine_key() -> bool:
    """Does the CLI config hold a machine key, for this tap's server or not? (`tap revoke`: not this plugin's key.)"""
    return _load_marked_token(cfg._read_probe_config()) is not None  # noqa: SLF001 -- the one reader


def load_machine_key() -> str | None:
    """The CLI config's machine key, only when it may go to this tap's server (D26: its own `base_url`)."""
    context = cfg._read_probe_config()  # noqa: SLF001 -- the one reader of the CLI config
    token = _load_marked_token(context)
    if token is None:
        return None
    try:
        url = cfg.api_base_url()
    except cfg.APIBaseURLUnset:
        return None
    home = context.get("base_url")
    if not isinstance(home, str) or not cfg.is_same_server(url, home):
        return None
    return token


def is_switched_on() -> bool:
    """This agent's local switch (D16): its capture installed (the state folder) and not turned off here."""
    try:
        return cfg.plugin_dir().is_dir() and not cfg.killswitch_active()
    except OSError:
        return False


def load_usable_machine_key(paired: str | None, *, should_ask_server: bool) -> str | None:
    """The machine key when the tap should upload with it, else None.

    Never for an agent switched off or never installed here (D16). Beside a paired `.token`, only once the server
    said the switch is on and the `.token` is this team's (D17, `fetch_verdict`): until then the `.token` keeps
    shipping. `should_ask_server`: may ask now (False on the hooks' fast paths)."""
    machine = load_machine_key()
    if machine is None or not is_switched_on():
        return None
    if paired is None and _is_pairing_unreadable():
        return None  # a `.token` this process cannot read now is no proof there is none (D17): keep the legacy path
    if paired is None or paired == machine:
        return machine
    verdict = get_verdict(machine, paired, should_ask_server=should_ask_server)
    return machine if verdict == VERDICT_MACHINE else None


def _is_pairing_unreadable() -> bool:
    """Is there a `.token` this process cannot read (permissions, a folder in its place)?"""
    path = cfg.token_file()
    try:
        path.read_bytes()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


#: Fingerprints of the keys this process has seen as the machine key: such a key keeps its limit for good, so one
#: still held in memory after the config moved on (a new sign-in, a config mid-write) never goes out bare.
_machine_fingerprints: set[str] = set()


def get_upload_headers(bearer: str | None) -> dict[str, str]:
    """What goes beside `Authorization` on the transcript doors: for the machine key, the `daemon` limit and this
    machine's id; for any other key, nothing."""
    if not bearer or not bearer.startswith(PAT_PREFIX):
        return {}
    fingerprint = _get_fingerprint(bearer)
    if fingerprint not in _machine_fingerprints:
        if bearer != load_machine_key():
            return {}
        _machine_fingerprints.add(fingerprint)
    from tap import device_identity  # lazy: the hooks' token check never needs it

    device = device_identity.load_device_instance_id()
    return {KEY_LIMIT_HEADER: DAEMON_KEY_LIMIT, **({DEVICE_HEADER: device} if device else {})}


def _owner_file() -> Path:
    return cfg.plugin_dir() / OWNER_FILENAME


#: The last verdict this process wrote, per file: what it reads when the file cannot be kept (a read-only plugin
#: folder), so the recorder's per-tick token check does not ask the server again on every tick.
_kept_records: dict[str, dict] = {}


def _load_owner_record() -> dict:
    path = _owner_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _kept_records.get(str(path), {})
    return data if isinstance(data, dict) else {}


def _get_record_age(record: dict, now: float) -> float:
    """Seconds since the record was written; an unreadable time reads as long ago (ask again)."""
    try:
        return now - float(record.get("at") or 0)
    except (TypeError, ValueError):
        return float("inf")


def _save_owner_record(record: dict) -> None:
    path = _owner_file()
    _kept_records[str(path)] = record
    try:
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except OSError:
        log.debug("machine key verdict not kept", exc_info=True)


def get_verdict(machine: str, paired: str, *, should_ask_server: bool, now: float | None = None) -> str | None:
    """The kept verdict for this (machine key, `.token`, agent), asking the server when there is none or a
    "keep the `.token`" is `OWNER_RETRY_SECONDS` old. A "machine" verdict is kept for good."""
    now = time.time() if now is None else now
    pair = {"machine_key": _get_fingerprint(machine), "paired_key": _get_fingerprint(paired),
            "source": cfg.capture_source()}
    record = _load_owner_record()
    if all(record.get(key) == value for key, value in pair.items()):
        if record.get("verdict") == VERDICT_MACHINE:
            return VERDICT_MACHINE
        if _get_record_age(record, now) < OWNER_RETRY_SECONDS:
            return record.get("verdict")
    if not should_ask_server:
        return None
    verdict = fetch_verdict(machine, paired)
    if verdict != VERDICT_MACHINE:
        # Another recorder may have kept "machine" while this one asked: a slower failed answer never undoes it
        # (after the first upload the `.token` is retired, D19).
        kept = _load_owner_record()
        if all(kept.get(key) == value for key, value in pair.items()) and kept.get("verdict") == VERDICT_MACHINE:
            return VERDICT_MACHINE
    _save_owner_record({**pair, "verdict": verdict, "at": now})
    return verdict


def fetch_verdict(machine: str, paired: str) -> str | None:
    """"machine" when the server says the machine key may replace the `.token`, "token" when it says no, None
    when it gave no answer. Three questions, all must agree:

    1. The setting door (machine key, `read`, this machine's id): this agent is ON here (D16: else the machine
       key is refused) and the machine's own capture keys are no other team's (`legacy_key_owner`, D17).
    2. The `.token` itself, on the receipts door: its team. A `tap pair` key is tied to no machine, so the
       setting door cannot see it (`none` vouches for nothing).
    3. The machine key on `/v1/me`: its team. 2 and 3 must be the same team."""
    from tap import device_identity  # lazy: the hooks' token check never needs it

    device = device_identity.load_device_instance_id()
    if device is None:
        return None
    try:
        base = cfg.api_base_url()
    except cfg.APIBaseURLUnset:
        return None
    source = quote(cfg.capture_source(), safe="")
    machine_headers = {KEY_LIMIT_HEADER: READ_KEY_LIMIT, DEVICE_HEADER: device}
    setting = _fetch_json(base + SETTING_PATH.format(source=source), machine, machine_headers)
    if setting is None:
        return None
    if setting.get("state") != "on" or setting.get("legacy_key_owner") not in (OWNER_NONE, OWNER_SAME):
        log.info("machine key: keeps this agent's .token (switch %s, its keys' team %s)",
                 setting.get("state"), setting.get("legacy_key_owner"))
        return VERDICT_TOKEN
    paired_team = _fetch_json(base + RECEIPTS_PATH.format(source=source), paired, {})
    machine_team = _fetch_json(base + ME_PATH, machine, machine_headers)
    if paired_team is None or machine_team is None:
        return None
    paired_id, machine_id = paired_team.get("customer_id"), machine_team.get("customer_id")
    if not isinstance(paired_id, str) or not paired_id or paired_id != machine_id:
        log.info("machine key: keeps this agent's .token (it is another team's)")
        return VERDICT_TOKEN
    return VERDICT_MACHINE


def _fetch_json(url: str, bearer: str, headers: dict[str, str]) -> dict | None:
    """A JSON object from a GET, or None on any other answer (a refusal, offline, a bad body)."""
    # Here, not at the top: `httpclient` needs Python 3.11 (`datetime.UTC`), and the hooks' token check
    # (`hook_env`, on whatever `python3` is first on PATH: Apple's is 3.9) loads this module and never asks.
    from tap import httpclient

    try:
        response = httpclient.get_json(url, bearer=bearer, timeout=OWNER_TIMEOUT_SECONDS, headers=headers)
    except Exception:  # noqa: BLE001 -- a cut-off answer (`IncompleteRead`) is no answer: the `.token` keeps shipping
        log.info("machine key: no answer from %s (a broken reply)", url.rsplit("/", 1)[-1])
        return None
    if response.classification != httpclient.Classification.SUCCESS:
        log.info("machine key: no answer from %s (%s)", url.rsplit("/", 1)[-1], response.status)
        return None
    try:
        body = json.loads(response.body or b"{}")
    except ValueError:
        return None
    return body if isinstance(body, dict) else None
