"""Tests for the reversal detector.

Covers price-action (Engulfing, Pin Bar, Doji), classical (RSI, MACD, BB)
and Smart-Money-Concept (Liquidity Sweep, CHoCH, MTF conflict) patterns
plus the mixed-signals safety guard.
"""

from types import SimpleNamespace

from src.analysis.reversal_detector import (
    detect,
    REVERSAL_BULLISH,
    REVERSAL_BEARISH,
)
from src.data.tradingview_feed import TVSnapshot, TVMultiTimeframe


def _cfg():
    return SimpleNamespace(strategy={"rsi_overbought": 70, "rsi_oversold": 30})


def _snap(**over):
    price = over.pop("price", 100.0)
    open_ = over.pop("open", price)
    high = over.pop("high", price * 1.001)
    low = over.pop("low", price * 0.999)
    trend = over.pop("trend", "Bullish")
    candle = over.pop("candle", {"type": "Bullish", "body_ratio": 0.5, "strength": "Moderate"})
    rsi = over.pop("rsi", 55.0)
    macd_cross = over.pop("macd_cross", "Neutral")
    bb_upper = over.pop("bb_upper", price * 1.02)
    bb_lower = over.pop("bb_lower", price * 0.98)
    support = over.pop("support", price * 0.98)
    resistance = over.pop("resistance", price * 1.02)
    return TVSnapshot(
        symbol=over.pop("symbol", "XAUUSD"),
        exchange="OANDA", timeframe="1h",
        price=price, open=open_, high=high, low=low, volume=100.0,
        indicators={
            "rsi": {"value": rsi},
            "atr": {"value": price * 0.005},
            "macd": {"crossover": macd_cross, "histogram": 0.1 if "Bull" in macd_cross else -0.1},
            "bollinger_bands": {"upper": bb_upper, "lower": bb_lower, "position": ""},
            "support_resistance": {"nearest_support": support, "nearest_resistance": resistance},
        },
        market_structure={"trend": trend, "candle": candle},
    )


def _mtf(trend="bullish"):
    return TVMultiTimeframe(symbol="XAUUSD", aligned=True, trend=trend,
                            bias_per_tf={"4h": trend, "1D": trend})


def test_returns_no_direction_on_flat_neutral_snapshot():
    r = detect(_snap(rsi=55.0, macd_cross="Neutral"), _mtf(), _cfg())
    # Neutral RSI, no reversal candle, no wick sweep — nothing should fire.
    assert r.direction == ""
    assert r.confidence == 0.0


def test_bullish_pin_bar_at_support_fires_bullish():
    # Small body, long lower wick, close near support — textbook rejection.
    r = detect(
        _snap(price=100.10, open=100.09, high=100.11, low=99.50,
              support=99.55, rsi=40.0, trend="Bearish"),
        _mtf(trend="bullish"),
        _cfg(),
    )
    assert r.direction == REVERSAL_BULLISH
    assert any("Pin Bar" in p for p in r.patterns)
    assert r.confidence >= 0.15


def test_bearish_engulfing_fires_bearish_and_uses_high_as_invalidation():
    # Big-body bearish candle against a bullish trend
    r = detect(
        _snap(price=99.0, open=100.0, high=100.2, low=98.9,
              rsi=72.0, trend="Bullish",
              candle={"type": "Bearish", "body_ratio": 0.9, "strength": "Strong"}),
        _mtf(trend="bullish"),
        _cfg(),
    )
    assert r.direction == REVERSAL_BEARISH
    assert r.invalidation == 100.2  # the recent high
    assert any("Engulfing" in p for p in r.patterns) or any("CHoCH" in p for p in r.patterns)


def test_liquidity_sweep_up_flags_bearish_reversal():
    # Wick pierces resistance but close back below it — classic SMC sweep.
    r = detect(
        _snap(price=100.5, open=100.3, high=101.5, low=100.2,
              resistance=101.0, trend="Bullish",
              candle={"type": "Bearish", "body_ratio": 0.4, "strength": "Moderate"}),
        _mtf(trend="bullish"),
        _cfg(),
    )
    assert r.direction == REVERSAL_BEARISH
    assert any("Sweep" in p for p in r.patterns)


def test_rsi_overbought_alone_leans_bearish():
    r = detect(_snap(rsi=82.0, macd_cross="Bearish"), _mtf(), _cfg())
    assert r.direction == REVERSAL_BEARISH
    assert any("Overbought" in p for p in r.patterns)


def test_rsi_oversold_alone_leans_bullish():
    r = detect(_snap(rsi=22.0, macd_cross="Bullish"), _mtf(), _cfg())
    assert r.direction == REVERSAL_BULLISH
    assert any("Oversold" in p for p in r.patterns)


def test_bb_extreme_upper_reversal_bearish():
    r = detect(_snap(price=102.5, bb_upper=102.0, rsi=68.0,
                     candle={"type": "Bearish", "body_ratio": 0.6, "strength": "Moderate"},
                     trend="Bullish"),
               _mtf(), _cfg())
    assert r.direction == REVERSAL_BEARISH
    assert any("BB" in p for p in r.patterns)


def test_choch_bullish_against_bearish_trend():
    r = detect(
        _snap(price=101.0, open=100.0, high=101.1, low=99.9,
              rsi=48.0, trend="Bearish",
              candle={"type": "Bullish", "body_ratio": 0.8, "strength": "Strong"}),
        _mtf(trend="bearish"),
        _cfg(),
    )
    assert r.direction == REVERSAL_BULLISH
    assert any("CHoCH" in p or "Conflict" in p for p in r.patterns)


def test_zero_price_snapshot_returns_no_direction():
    r = detect(_snap(price=0.0, open=0.0, high=0.0, low=0.0), _mtf(), _cfg())
    assert r.direction == ""
    assert any("unusable" in w for w in r.warnings)
