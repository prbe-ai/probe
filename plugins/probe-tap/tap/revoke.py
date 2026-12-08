"""`python -m tap revoke` — revoke this device server-side, then wipe local state.

The token is kept until the server answers 2xx (C7): wiped on a failed revoke, it would stay valid on
the server with nothing here able to revoke it again. Offline, it says so and exits 1; run it again
later, or revoke the device in the dashboard. The server's revoke is idempotent (an already-revoked
token answers ok). A failure that will not pass by itself (no host on record, a 4xx that is not the
server's answer, such as a proxy's 403) says how to disconnect this machine anyway.
"""

from __future__ import annotations

import contextlib
import json
import os
import sys

from tap import config as cfg
from tap import httpclient
from tap.storage import Storage

_META_KEYS_TO_WIPE = (
    "device_id",
    "customer_id",
    "paired_at",
    "last_successful_post_at",
    "last_401_at",
    "last_401_token_sha256",
)


def run() -> int:
    token = cfg.load_token()

    if token:
        try:
            url = cfg.api_base_url() + cfg.REVOKE_PATH
        except cfg.APIBaseURLUnset as exc:
            # No host on record (e.g. a manual token with no base_url pinned): nothing to ask.
            return _kept(str(exc), is_lasting=True)
        body = json.dumps({"reason": cfg.REVOKE_REASON_UNINSTALL}).encode("utf-8")
        resp = httpclient.post_json(url, body, bearer=token)
        if resp.classification != httpclient.Classification.SUCCESS:
            # A 4xx that is not the server's answer repeats; a 408 or a 429 passes (it is retry-later).
            is_lasting = resp.classification == httpclient.Classification.POISON and resp.status not in (408, 429)
            return _kept(resp.error or f"status {resp.status}", is_lasting=is_lasting)

    with contextlib.suppress(FileNotFoundError):
        os.remove(cfg.token_file())

    storage = Storage(cfg.state_db_path())
    try:
        for k in _META_KEYS_TO_WIPE:
            storage.delete_meta(k)
        storage.clear_outbox()
    finally:
        storage.close()

    print("Revoked. Local credentials and state cleared.")
    return 0


def _kept(why: str, *, is_lasting: bool = False) -> int:
    """The token stays; `is_lasting`: running it again fails the same way, so say how to clear it."""
    if is_lasting:
        then = (f"It will fail the same way again: to disconnect this machine, revoke the device in the "
                f"dashboard, then delete {cfg.token_file()}.")
    else:
        then = "The device token is kept, so this can be run again; or revoke the device in the dashboard."
    print(f"server-side revoke failed: {why}. {then}", file=sys.stderr)
    return 1


def main(_argv: list[str] | None = None) -> int:
    return run()


if __name__ == "__main__":
    sys.exit(main())
