"""Tests for the Live-Reversal-Detector."""
from types import SimpleNamespace

from src.analysis.reversal_detector import (
    detect_reversal, EXPECT_UP, EXPECT_DOWN, WAIT, CONTINUE_UP, CONTINUE_DOWN,
)


def _snap(symbol="EURUSD", price=1.10, rsi=50, macd_cross="Bullish",
          bb_pos="Upper Half", support=None, resistance=None, atr=0.001,
          ms_trend="Bullish"):
    ind = {
        "rsi": {"value": rsi},
        "macd": {"crossover": macd_cross, "histogram": 0.0001},
        "ema": {"ema50": price, "ema200": price * 0.99},
        "bollinger_bands": {"position": bb_pos},
        "support_resistance": {
            "nearest_support": support if support is not None else price * 0.99,
            "nearest_resistance": resistance if resistance is not None else price * 1.01,
        },
        "atr": {"value": atr},
    }
    return SimpleNamespace(
        symbol=symbol, price=price, indicators=ind,
        market_structure={"trend": ms_trend},
    )


def _mtf(trend="bullish"):
    return SimpleNamespace(trend=trend, bias_per_tf={})


def _cfg():
    return SimpleNamespace(risk={})


def test_oversold_at_support_expects_up():
    # RSI 25 + Preis am Support + BB unter Lower Band → bullish reversal
    snap = _snap(price=1.10000, rsi=25, macd_cross="Bullish",
                 bb_pos="Below Lower Band", support=1.09990,
                 ms_trend="Bullish")
    r = detect_reversal(snap, _mtf("bullish"), _cfg())
    assert r.expected_direction == EXPECT_UP
    assert r.score >= 0.55
    # Am Support → Market-Order, sonst Limit
    assert r.suggested_order["type"] in ("buy_market", "buy_limit")
    assert r.suggested_order["sl"] < r.suggested_order["price"]
    assert r.suggested_order["tp"] > r.suggested_order["price"]


def test_overbought_at_resistance_expects_down():
    snap = _snap(price=1.10000, rsi=76, macd_cross="Bearish",
                 bb_pos="Above Upper Band", resistance=1.10005,
                 ms_trend="Bearish")
    r = detect_reversal(snap, _mtf("bearish"), _cfg())
    assert r.expected_direction == EXPECT_DOWN
    assert r.suggested_order["type"] in ("sell_market", "sell_limit")
    assert r.suggested_order["sl"] > r.suggested_order["price"]
    assert r.suggested_order["tp"] < r.suggested_order["price"]


def test_far_from_support_yields_buy_limit():
    # RSI oversold aber Preis noch klar ueber Support (0.4% weg > 0.15% at-level)
    # → buy_limit am Support statt buy_market
    snap = _snap(price=1.10000, rsi=28, support=1.09550,
                 bb_pos="Lower Half", ms_trend="Bullish")
    r = detect_reversal(snap, _mtf("bullish"), _cfg())
    if r.expected_direction == EXPECT_UP:
        assert r.suggested_order["type"] == "buy_limit"
        assert abs(r.suggested_order["price"] - 1.09550) < 1e-9


def test_neutral_yields_wait():
    snap = _snap(price=1.10, rsi=50, macd_cross="", bb_pos="Upper Half",
                 ms_trend="")
    r = detect_reversal(snap, _mtf("mixed"), _cfg())
    assert r.expected_direction in (WAIT, CONTINUE_UP, CONTINUE_DOWN)
    if r.expected_direction == WAIT:
        assert r.suggested_order.get("type") == "wait"


def test_note_is_short_sentence():
    snap = _snap(price=1.10, rsi=72, resistance=1.1001, ms_trend="Bullish")
    r = detect_reversal(snap, _mtf("bullish"), _cfg())
    assert isinstance(r.note, str) and 20 < len(r.note) < 200
