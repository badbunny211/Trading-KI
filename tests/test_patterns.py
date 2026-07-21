"""Regression tests for the user-pattern DSL evaluator."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.patterns_engine.user_patterns import UserPattern, evaluate


def _rising_bars(n=250, base=100.0):
    close = base + np.linspace(0, 5, n)
    high  = close + 0.1
    low   = close - 0.1
    openp = np.r_[close[0], close[:-1]]
    idx = pd.date_range("2025-01-01", periods=n, freq="15min")
    return pd.DataFrame({"open": openp, "high": high, "low": low, "close": close},
                        index=idx)


def test_greater_than_condition_matches():
    pat = UserPattern(
        name="above_100",
        direction="long",
        confidence=0.6,
        timeframe="M15",
        symbols=["EURUSD"],
        conditions=[{"op": ">", "left": {"src": "close"}, "right": {"const": 100.0}}],
        path=Path("."),
    )
    df = _rising_bars()
    det = evaluate(pat, "EURUSD", df)
    assert det.direction == "long"


def test_symbol_filter_blocks_wrong_symbol():
    pat = UserPattern(
        name="only_gold",
        direction="long",
        confidence=0.6,
        timeframe="M15",
        symbols=["XAUUSD"],
        conditions=[{"op": ">", "left": {"src": "close"}, "right": {"const": 0}}],
        path=Path("."),
    )
    df = _rising_bars()
    assert evaluate(pat, "EURUSD", df).direction == ""


def test_crossed_up_last_bar():
    df = _rising_bars(n=250, base=100.0)
    # rolling_high(20, offset=1) is close-2 from the past; make sure the
    # last bar clearly exceeds the previous 20-bar high.
    df.loc[df.index[-1], "close"] = df["close"].iloc[-2] + 5.0
    pat = UserPattern(
        name="break_high",
        direction="long",
        confidence=0.7,
        timeframe="M15",
        symbols=[],
        conditions=[{
            "op": "crossed_up",
            "left":  {"src": "close"},
            "right": {"src": "rolling_high", "period": 20, "offset": 1},
        }],
        path=Path("."),
    )
    det = evaluate(pat, "EURUSD", df)
    assert det.direction == "long"


def test_example_pattern_file_is_valid_json():
    root = Path(__file__).resolve().parents[1]
    for f in (root / "patterns").glob("*.json"):
        data = json.loads(f.read_text())
        for key in ("name", "direction", "confidence", "conditions"):
            assert key in data, f"{f.name} missing {key}"
        assert data["direction"] in ("long", "short")
