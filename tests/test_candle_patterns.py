"""Tests fuer die aus Chart-Bildern abgeleiteten Kerzen-Muster.

Fuer jedes Muster:
  - laedt die JSON-Regel
  - baut einen synthetischen DataFrame, der die Konstellation abbildet
  - erwartet dass evaluate() ein Detection-Objekt mit direction != "" liefert
  - Gegenprobe: ein invertierter Setup darf NICHT matchen
"""
from pathlib import Path

import numpy as np
import pandas as pd

from src.patterns_engine.user_patterns import load_patterns, evaluate


PATTERNS_DIR = Path(__file__).resolve().parents[1] / "patterns"


def _flat_history(n=250, price=1.10, freq="15min"):
    """N flat bars als Vorlauf fuer EMA/RSI-Warm-Up."""
    idx = pd.date_range("2026-01-01", periods=n, freq=freq)
    close = np.full(n, price)
    return pd.DataFrame({
        "open": close.copy(), "high": close + 0.0001,
        "low": close - 0.0001, "close": close.copy(),
        "volume": np.ones(n),
    }, index=idx)


def _get_pattern(name):
    pats = load_patterns(PATTERNS_DIR)
    for p in pats:
        if p.name == name:
            return p
    raise AssertionError(f"pattern {name} not loaded")


# ── 3-Bar Continuation Bullish ────────────────────────────────────────
def test_3bar_bull_matches_ideal_setup():
    df = _flat_history(n=210)
    # 3-Bar-Setup an letzter Position:
    # Bar -3 (offset 2): grosse gruene Kerze
    # Bar -2 (offset 1): kleine rote Kerze innerhalb Range der Bar -3
    # Bar -1 (offset 0): grosse gruene Kerze, close > high(Bar -3)
    df.iloc[-3] = [1.1000, 1.1030, 1.0995, 1.1025, 1.0]     # grün, high 1.1030
    df.iloc[-2] = [1.1024, 1.1028, 1.1010, 1.1015, 1.0]     # rot, high < 1.1030, low > 1.0995
    df.iloc[-1] = [1.1016, 1.1050, 1.1015, 1.1045, 1.0]     # grün, close 1.1045 > 1.1030
    pat = _get_pattern("3bar_continuation_bullish")
    det = evaluate(pat, "EURUSD", df)
    assert det.direction == "long"


def test_3bar_bull_does_not_match_flat():
    df = _flat_history(n=210)
    pat = _get_pattern("3bar_continuation_bullish")
    det = evaluate(pat, "EURUSD", df)
    assert det.direction == ""


# ── 3-Bar Continuation Bearish ────────────────────────────────────────
def test_3bar_bear_matches_ideal_setup():
    df = _flat_history(n=210)
    df.iloc[-3] = [1.1030, 1.1035, 1.1000, 1.1005, 1.0]     # rot (impulse down)
    df.iloc[-2] = [1.1006, 1.1020, 1.1002, 1.1015, 1.0]     # grün, innerhalb
    df.iloc[-1] = [1.1014, 1.1016, 1.0980, 1.0985, 1.0]     # rot, close < 1.1000 low
    pat = _get_pattern("3bar_continuation_bearish")
    det = evaluate(pat, "EURUSD", df)
    assert det.direction == "short"


def test_3bar_bear_does_not_match_bull_setup():
    df = _flat_history(n=210)
    df.iloc[-3] = [1.1000, 1.1030, 1.0995, 1.1025, 1.0]
    df.iloc[-2] = [1.1024, 1.1028, 1.1010, 1.1015, 1.0]
    df.iloc[-1] = [1.1016, 1.1050, 1.1015, 1.1045, 1.0]
    pat = _get_pattern("3bar_continuation_bearish")
    det = evaluate(pat, "EURUSD", df)
    assert det.direction == ""


# ── Bullish Engulfing after Downtrend ─────────────────────────────────
def test_bullish_engulfing_matches_after_downtrend():
    # Deutlich fallender Downtrend, damit RSI unter 45 landet.
    n = 250
    idx = pd.date_range("2026-01-01", periods=n, freq="15min")
    price = np.linspace(1.20, 1.10, n)
    high = price + 0.0002
    low = price - 0.0002
    openp = np.r_[price[0], price[:-1]]
    df = pd.DataFrame({"open": openp, "high": high, "low": low,
                       "close": price, "volume": np.ones(n)}, index=idx)
    # Letzte zwei Bars: bearish Kerze, dann kleine bullish engulfing
    df.iloc[-2] = [1.1005, 1.1006, 1.0995, 1.0998, 1.0]     # rot
    df.iloc[-1] = [1.0996, 1.1008, 1.0995, 1.1006, 1.0]     # grün, engulfing (kleiner Move)
    pat = _get_pattern("bullish_engulfing_after_downtrend")
    det = evaluate(pat, "EURUSD", df)
    assert det.direction == "long"


def test_bullish_engulfing_does_not_match_when_prev_bar_is_green():
    df = _flat_history(n=210)
    df.iloc[-2] = [1.10, 1.1005, 1.0999, 1.1004, 1.0]       # gruen
    df.iloc[-1] = [1.1004, 1.1010, 1.1003, 1.1008, 1.0]     # gruen
    pat = _get_pattern("bullish_engulfing_after_downtrend")
    det = evaluate(pat, "EURUSD", df)
    assert det.direction == ""


# ── Bearish Engulfing after Push ──────────────────────────────────────
def test_bearish_engulfing_matches_after_push():
    n = 250
    idx = pd.date_range("2026-01-01", periods=n, freq="15min")
    # Steiler Uptrend so dass RSI ueber 55 landet.
    price = np.linspace(1.00, 1.11, n)
    high = price + 0.0002
    low = price - 0.0002
    openp = np.r_[price[0], price[:-1]]
    df = pd.DataFrame({"open": openp, "high": high, "low": low,
                       "close": price, "volume": np.ones(n)}, index=idx)
    # Push + Rejection: 2 gruene Bars, dann kleine rote engulfing
    df.iloc[-3] = [1.1090, 1.1105, 1.1088, 1.1102, 1.0]     # gruen (Push)
    df.iloc[-2] = [1.1102, 1.1112, 1.1100, 1.1108, 1.0]     # gruen (Push 2)
    df.iloc[-1] = [1.1110, 1.1112, 1.1096, 1.1100, 1.0]     # kleine rote engulfing
    pat = _get_pattern("bearish_engulfing_after_push")
    det = evaluate(pat, "EURUSD", df)
    assert det.direction == "short"


def test_bearish_engulfing_does_not_match_in_downtrend():
    df = _flat_history(n=210, price=1.10)
    # 2 rote Bars + rote Bar - kein Push -> darf nicht matchen
    df.iloc[-3] = [1.1010, 1.1012, 1.1000, 1.1002, 1.0]     # rot
    df.iloc[-2] = [1.1002, 1.1004, 1.0990, 1.0992, 1.0]     # rot
    df.iloc[-1] = [1.0992, 1.0994, 1.0980, 1.0982, 1.0]     # rot
    pat = _get_pattern("bearish_engulfing_after_push")
    det = evaluate(pat, "EURUSD", df)
    assert det.direction == ""


def test_all_new_patterns_load_without_error():
    pats = load_patterns(PATTERNS_DIR)
    names = {p.name for p in pats}
    for expected in (
        "3bar_continuation_bullish",
        "3bar_continuation_bearish",
        "bullish_engulfing_after_downtrend",
        "bearish_engulfing_after_push",
    ):
        assert expected in names, f"pattern {expected} missing"
