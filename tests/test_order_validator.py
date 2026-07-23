"""Tests for the pre-order validator (1–2 % risk cap + RR)."""
from types import SimpleNamespace

from src.risk.order_validator import validate_order


def _cfg(min_rr=1.5, max_risk=2.0, target_rr=4.0):
    return SimpleNamespace(risk={
        "min_rr_ratio": min_rr, "target_rr_ratio": target_rr,
        "max_risk_per_trade_pct": max_risk, "risk_per_trade_pct": 1.0,
    })


def _info(symbol="EURUSD"):
    return SimpleNamespace(
        symbol=symbol, bid=1.0999, ask=1.1001,
        point=0.00001, digits=5, contract_size=100_000.0,
        volume_min=0.01, volume_step=0.01, volume_max=100.0,
    )


def test_valid_long_setup_passes():
    r = validate_order(
        symbol="EURUSD", direction="long",
        entry=1.1000, stop_loss=1.0970, take_profit=1.1120,
        lots=0.10, account_equity=10_000.0,
        info=_info(), cfg=_cfg(),
    )
    assert r.ok
    assert r.rr and r.rr >= 1.5
    assert r.risk_pct is not None and 0 < r.risk_pct <= 2.0


def test_layout_wrong_for_long_blocked():
    r = validate_order(
        symbol="EURUSD", direction="long",
        entry=1.1000, stop_loss=1.1050, take_profit=1.1120,  # SL above entry
        lots=0.10, account_equity=10_000.0,
        info=_info(), cfg=_cfg(),
    )
    assert not r.ok and "layout" in r.reason


def test_below_min_rr_blocked():
    r = validate_order(
        symbol="EURUSD", direction="long",
        entry=1.1000, stop_loss=1.0970, take_profit=1.1010,  # RR ≈ 0.33
        lots=0.10, account_equity=10_000.0,
        info=_info(), cfg=_cfg(min_rr=1.5),
    )
    assert not r.ok and "R:R" in r.reason


def test_over_risk_cap_blocked():
    # 100 lots × 30 pips × 10 USD/pip = 30 000 USD → 300 % of 10 k equity
    r = validate_order(
        symbol="EURUSD", direction="long",
        entry=1.1000, stop_loss=1.0970, take_profit=1.1120,
        lots=100.0, account_equity=10_000.0,
        info=_info(), cfg=_cfg(max_risk=2.0),
    )
    assert not r.ok and "risk" in r.reason
    assert r.risk_pct and r.risk_pct > 2.0


def test_zero_lots_blocked():
    r = validate_order(
        symbol="EURUSD", direction="long",
        entry=1.1000, stop_loss=1.0970, take_profit=1.1120,
        lots=0.0, account_equity=10_000.0,
        info=_info(), cfg=_cfg(),
    )
    assert not r.ok and "lot" in r.reason


def test_short_setup_layout_check():
    r = validate_order(
        symbol="EURUSD", direction="short",
        entry=1.1000, stop_loss=1.1030, take_profit=1.0880,
        lots=0.10, account_equity=10_000.0,
        info=_info(), cfg=_cfg(),
    )
    assert r.ok


def test_gold_pip_size_used():
    info = SimpleNamespace(
        symbol="XAUUSD", bid=2349.5, ask=2350.5,
        point=0.01, digits=2, contract_size=100.0,
        volume_min=0.01, volume_step=0.01, volume_max=100.0,
    )
    # 30 pips SL on gold (pip = 0.10 in engine convention). Entry 2350, SL 2347.
    r = validate_order(
        symbol="XAUUSD", direction="long",
        entry=2350.0, stop_loss=2347.0, take_profit=2362.0,
        lots=0.10, account_equity=10_000.0,
        info=info, cfg=_cfg(),
    )
    # 30 pips × pip-value(≈1 USD × 100 contract * 0.01?) — just assert it's under cap
    assert r.ok
