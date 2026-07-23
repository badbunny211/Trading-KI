"""Tests for tv_signal.build_tv_signal."""
from types import SimpleNamespace

from src.analysis.tv_signal import build_tv_signal
from src.data.tradingview_feed import TVSnapshot, TVMultiTimeframe


def _cfg(min_conf=3, min_rr=1.5, min_score=0.4, target_rr=4.0):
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
        risk={
            "min_rr_ratio": min_rr,
            "target_rr_ratio": target_rr,
            "max_sl_pips": {"default": 30, "EURUSD": 30},
            "max_tp_pips": {"default": 30, "EURUSD": 30},
        },
    )


def _bullish_snap(price=1.10):
    ind = {
        "rsi": {"value": 60},
        "atr": {"value": price * 0.0008},        # ~9 pips ATR on EURUSD
        "ema": {"ema20": price * 1.001, "ema50": price * 0.997, "ema200": price * 0.99},
        "macd": {"crossover": "Bullish"},
        "adx": {"value": 30, "trend_strength": "Strong Trend"},
        "bollinger_bands": {"upper": price * 1.002, "middle": price, "lower": price * 0.998,
                            "width": 0.02},
        "support_resistance": {"nearest_support": price * 0.998,
                               "nearest_resistance": price * 1.002},
    }
    return TVSnapshot(
        symbol="EURUSD", exchange="OANDA", timeframe="15m",
        price=price, open=price, high=price * 1.0002, low=price * 0.9998,
        volume=1000.0,
        indicators=ind,
        market_structure={"trend": "Bullish", "trend_strength": "Strong"},
        tv_recommendation={"overall_signal": "Buy"},
    )


def _mtf_bull():
    return TVMultiTimeframe(symbol="EURUSD", aligned=True, trend="bullish",
                            bias_per_tf={"1D": "bullish", "4h": "bullish"})


def test_bullish_confluence_produces_long_signal():
    sig, read = build_tv_signal("EURUSD", _bullish_snap(), _mtf_bull(), _cfg())
    assert sig is not None
    assert sig.direction == "long"
    assert sig.entry > 0 and sig.stop_loss < sig.entry < sig.take_profit
    assert sig.rr >= 1.5
    # Neue Regel: SL und TP beide ≤ 30 pips
    pip = 0.0001
    assert abs(sig.entry - sig.stop_loss) / pip <= 30.1
    assert abs(sig.take_profit - sig.entry) / pip <= 30.1
    assert "chart_regime" in sig.detectors


def test_min_confluence_gate_blocks_below_threshold():
    sig, _ = build_tv_signal("EURUSD", _bullish_snap(), _mtf_bull(),
                             _cfg(min_conf=99))
    assert sig is None


def test_bearish_news_veto():
    sig, read = build_tv_signal("EURUSD", _bullish_snap(), _mtf_bull(),
                                _cfg(), news_sentiment=-0.9)
    assert sig is None
    assert any("news veto" in w for w in read.warnings)


def test_rr_shaped_up_to_target_within_caps():
    # SL ~13.5 pips (1.5 * 9), TP target = 4x = 54 pips → wird auf 30 pips
    # gecappt → R:R = 30/13.5 ≈ 2.2 (immer noch über min_rr 1.5) → passt.
    cfg = _cfg(min_rr=1.5, target_rr=4.0)
    sig, _ = build_tv_signal("EURUSD", _bullish_snap(), _mtf_bull(), cfg)
    assert sig is not None
    # rr sollte deutlich über min_rr sein und ≤ target_rr
    assert 1.5 <= sig.rr <= 4.01
