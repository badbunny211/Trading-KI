"""Tests for the MT5 broker helpers.

The real MetaTrader5 package is Windows-only. The broker class itself
can't be instantiated on Linux, but the pure-Python helpers
(``_clamp_stops``, ``_pick_filling_options``) are covered here.
"""
from types import SimpleNamespace


def test_clamp_stops_no_op_when_far():
    from src.execution.mt5_broker import _clamp_stops
    sl, tp = _clamp_stops(
        direction="long", price=1.10000, sl=1.09500, tp=1.11000,
        point=0.00001, stops_level=10, digits=5,
    )
    assert sl == 1.09500
    assert tp == 1.11000


def test_clamp_stops_long_pushes_sl_and_tp():
    from src.execution.mt5_broker import _clamp_stops
    # SL at 1.09999 is 1 point away — stops_level 10 requires ≥ 11 points.
    sl, tp = _clamp_stops(
        direction="long", price=1.10000, sl=1.09999, tp=1.10001,
        point=0.00001, stops_level=10, digits=5,
    )
    assert sl < 1.09999
    assert tp > 1.10001
    assert round(1.10000 - sl, 5) >= round(11 * 0.00001, 5)
    assert round(tp - 1.10000, 5) >= round(11 * 0.00001, 5)


def test_clamp_stops_short_pushes_correctly():
    from src.execution.mt5_broker import _clamp_stops
    sl, tp = _clamp_stops(
        direction="short", price=1.10000, sl=1.10001, tp=1.09999,
        point=0.00001, stops_level=10, digits=5,
    )
    assert sl > 1.10001
    assert tp < 1.09999


def test_pick_filling_options_from_mask():
    # We provide a mock `mt5` module because the real one isn't importable.
    import sys, types
    fake = types.ModuleType("MetaTrader5")
    fake.ORDER_FILLING_IOC = 101
    fake.ORDER_FILLING_FOK = 102
    fake.ORDER_FILLING_RETURN = 103
    sys.modules["MetaTrader5"] = fake
    # Re-import so the module rebinds `mt5`
    import importlib, src.execution.mt5_broker as m
    importlib.reload(m)

    # Bitmask 1 (IOC only)
    info = SimpleNamespace(filling_mode=1)
    assert m._pick_filling_options(info) == [101]

    # Bitmask 1|4 (IOC + RETURN — RETURN bit is 4)
    info = SimpleNamespace(filling_mode=1 | 4)
    assert m._pick_filling_options(info) == [101, 103]

    # Bitmask 2 (FOK only)
    info = SimpleNamespace(filling_mode=2)
    assert m._pick_filling_options(info) == [102]

    # Unreported mask — fallback preference
    info = SimpleNamespace(filling_mode=0)
    opts = m._pick_filling_options(info)
    assert 101 in opts and 102 in opts and 103 in opts
