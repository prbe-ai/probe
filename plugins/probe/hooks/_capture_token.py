"""Which capture key an agent's tap uploads with, for hooks that cannot import `probe`.

Stdlib only, loaded by explicit path. The same order as the CLI's
`probe.shared.setup_state.capture_credentials.resolved_capture_credential`;
`tests/test_hook_capture_token.py` runs both on the same homes so they cannot drift.
"""

from __future__ import annotations

import json
import os
from typing import Any, Mapping


def load_capture_token(capture: Any, cli_config: Mapping[str, Any], env: Mapping[str, str] | None = None) -> str:
    """The key `capture` (a `_harness_registry.Capture` row) resolves, or "".

    Its tap folder's `.token`, else its token variable, else (only the harness that
    key was minted for, `cli_token_fallback`) the CLI config's `ingest_token`. "" with
    no address to send it to (`PROBE_BASE_URL`, the tap folder's `.config`, the CLI
    config's `base_url`), where the CLI resolves no credential either.
    `cli_config` is the CLI config's active context (`_telemetry_core.read_cli_config`)."""
    values = os.environ if env is None else env
    state_dir = str(capture.state_dir(values))
    try:
        with open(os.path.join(state_dir, ".token"), encoding="utf-8") as handle:
            token = handle.read().strip()
    except OSError:
        token = ""
    if not token:
        token = (values.get(capture.token_env) or "").strip()
    if not token and capture.cli_token_fallback:
        token = str(cli_config.get("ingest_token") or "").strip()
    return token if token and _has_address(state_dir, cli_config, values) else ""


def _has_address(state_dir: str, cli_config: Mapping[str, Any], env: Mapping[str, str]) -> bool:
    """Does any address the CLI reads for an upload exist (`resolved_capture_credential`)?"""
    try:
        with open(os.path.join(state_dir, ".config"), encoding="utf-8") as handle:
            plugin_config = json.load(handle)
    except (OSError, ValueError):
        plugin_config = {}
    if not isinstance(plugin_config, dict):
        plugin_config = {}
    addresses = (env.get("PROBE_BASE_URL"), plugin_config.get("api_base_url"), cli_config.get("base_url"))
    return any(str(address or "").strip().rstrip("/") for address in addresses)
