"""Tests for the config validator — especially the live-execution guard."""
from types import SimpleNamespace

import pytest

from src.config import _validate, Secrets


def _cfg(mode="paper", confirmed=False, secrets=None):
    secrets = secrets or Secrets(
        pushover_token="", pushover_user="",
        mt5_login=None, mt5_password=None, mt5_server=None, mt5_path=None,
        newsapi_key=None, alphavantage_key=None,
    )
    return SimpleNamespace(
        raw={"mode": {"trading_mode": mode, "live_execution_confirmed": confirmed}},
        trading_mode=mode,
        live_execution_confirmed=confirmed,
        symbols=["EURUSD"],
        risk={"risk_per_trade_pct": 0.5},
        secrets=secrets,
    )


def test_paper_mode_accepts_missing_credentials():
    _validate(_cfg("paper", False))


def test_live_mode_without_confirmation_only_warns():
    # Should not raise — just logs a warning
    _validate(_cfg("live", False))


def test_live_confirmed_without_credentials_raises():
    with pytest.raises(ValueError, match="MT5_LOGIN"):
        _validate(_cfg("live", True))


def test_live_confirmed_with_credentials_passes():
    secrets = Secrets(
        pushover_token="", pushover_user="",
        mt5_login=12345, mt5_password="pw", mt5_server="IC-Demo", mt5_path=None,
        newsapi_key=None, alphavantage_key=None,
    )
    _validate(_cfg("live", True, secrets=secrets))


def test_invalid_mode_raises():
    with pytest.raises(ValueError, match="invalid trading_mode"):
        _validate(_cfg("wonky", False))


def test_risk_too_high_raises():
    cfg = _cfg()
    cfg.risk["risk_per_trade_pct"] = 5.0
    with pytest.raises(ValueError, match="too high"):
        _validate(cfg)
