"""Tests for tv_signal.build_tv_signal."""
from types import SimpleNamespace

from src.analysis.tv_signal import build_tv_signal
from src.data.tradingview_feed import TVSnapshot, TVMultiTimeframe


def _cfg(min_conf=3, min_rr=1.5, min_score=0.4):
    return SimpleNamespace(
        raw={},
        strategy={
            "rsi_overbought": 70,
            "rsi_oversold": 30,
            "atr_sl_multiplier": 1.5,
            "atr_tp_multiplier": 3.0,
            "min_confluence": min_conf,
            "regime": {
                "adx_trend_threshold": 22,
                "adx_range_threshold": 18,
                "bbw_squeeze": 0.03,
                "against_grain_ok": False,
            },
            "chart_analysis": {
                "weight_trend": 0.35, "weight_momentum": 0.25,
                "weight_structure": 0.20, "weight_mtf": 0.20,
                "min_score": min_score,
            },
        },
        risk={"min_rr_ratio": min_rr},
    )


def _bullish_snap(price=65000.0):
    ind = {
        "rsi": {"value": 60},
        "atr": {"value": price * 0.01},
        "ema": {"ema20": price * 1.001, "ema50": price * 0.997, "ema200": price * 0.99},
        "macd": {"crossover": "Bullish"},
        "adx": {"value": 30, "trend_strength": "Strong Trend"},
        "bollinger_bands": {"upper": price * 1.02, "middle": price, "lower": price * 0.98,
                            "width": 0.04},
        "support_resistance": {"nearest_support": price * 0.98,
                               "nearest_resistance": price * 1.02},
    }
    return TVSnapshot(
        symbol="BTCUSDT", exchange="BINANCE", timeframe="15m",
        price=price, open=price, high=price * 1.002, low=price * 0.998,
        volume=1000.0,
        indicators=ind,
        market_structure={"trend": "Bullish", "trend_strength": "Strong"},
        tv_recommendation={"overall_signal": "Buy"},
    )


def _mtf_bull():
    return TVMultiTimeframe(symbol="BTCUSDT", aligned=True, trend="bullish",
                            bias_per_tf={"1D": "bullish", "4h": "bullish"})


def test_bullish_confluence_produces_long_signal():
    sig, read = build_tv_signal("BTCUSDT", _bullish_snap(), _mtf_bull(), _cfg())
    assert sig is not None
    assert sig.direction == "long"
    assert sig.entry > 0 and sig.stop_loss < sig.entry < sig.take_profit
    assert sig.rr >= 1.5
    assert "chart_regime" in sig.detectors


def test_min_confluence_gate_blocks_below_threshold():
    sig, _ = build_tv_signal("BTCUSDT", _bullish_snap(), _mtf_bull(),
                             _cfg(min_conf=99))
    assert sig is None


def test_bearish_news_veto():
    sig, read = build_tv_signal("BTCUSDT", _bullish_snap(), _mtf_bull(),
                                _cfg(), news_sentiment=-0.9)
    assert sig is None
    assert any("news veto" in w for w in read.warnings)


def test_rr_forced_to_min_rr_ratio():
    # apply_risk_shape now ENFORCES R:R = min_rr_ratio instead of gating on it.
    # Verify a 4:1 config produces exactly rr=4.0.
    cfg = _cfg(min_rr=4.0)
    sig, _ = build_tv_signal("BTCUSDT", _bullish_snap(), _mtf_bull(), cfg)
    assert sig is not None
    assert abs(sig.rr - 4.0) < 1e-9
