"""The daemon's ledger, as `probe companion` reads it and the supervisor prunes it."""

from __future__ import annotations

import pytest

from tap import companion_ledger as ledger_mod

SID = "11111111-2222-3333-4444-555555555555"
RUN = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


@pytest.fixture(autouse=True)
def _state(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))


def test_ledger_refuses_a_newer_format(tmp_path):
    ledger = ledger_mod.Ledger(SID)
    ledger._set_meta("format_version", str(ledger_mod.LEDGER_VERSION + 1))
    ledger.close()
    with pytest.raises(ledger_mod.LedgerVersionError):
        ledger_mod.Ledger(SID)


def test_a_decided_key_is_never_decided_twice():
    ledger = ledger_mod.Ledger(SID)
    kwargs = dict(idem_key="k", cycle=1, kind="note", target_type="run", target_id=RUN, payload={}, evidence={}, status="pending")
    assert ledger.add_proposal(**kwargs)
    assert not ledger.add_proposal(**kwargs)


def test_device_spend_ceiling(monkeypatch):
    monkeypatch.setenv(ledger_mod.ENV_DAILY_TOKEN_CEILING, "100")
    spend = ledger_mod.DeviceSpend()
    spend.add(60)
    assert not spend.exhausted()
    spend.add(60)
    assert spend.exhausted()
