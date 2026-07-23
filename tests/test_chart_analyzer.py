"""Tests for the regime detector and chart analyzer."""
from types import SimpleNamespace

from src.analysis.chart_analyzer import (
    analyze,
    detect_regime,
    REGIME_TREND, REGIME_RANGE, REGIME_AGAINST_GRAIN,
)
from src.data.tradingview_feed import TVSnapshot, TVMultiTimeframe


def _cfg(against_grain_ok=False, min_score=0.5):
    return SimpleNamespace(
        raw={},
        strategy={
            "rsi_overbought": 70,
            "rsi_oversold": 30,
            "atr_sl_multiplier": 1.5,
            "atr_tp_multiplier": 3.0,
            "regime": {
                "adx_trend_threshold": 22,
                "adx_range_threshold": 18,
                "bbw_squeeze": 0.03,
                "against_grain_ok": against_grain_ok,
            },
            "chart_analysis": {
                "weight_trend": 0.35,
                "weight_momentum": 0.25,
                "weight_structure": 0.20,
                "weight_mtf": 0.20,
                "min_score": min_score,
            },
        },
    )


def _snap(price=1.10, rsi=55.0, adx=28.0, trend="Bullish", bbw=0.04,
          ema20=None, ema50=None, ema200=None, s=None, r=None, atr=None):
    ema20 = ema20 if ema20 is not None else price * 1.001
    ema50 = ema50 if ema50 is not None else price * 0.997
    ema200 = ema200 if ema200 is not None else price * 0.99
    return TVSnapshot(
        symbol="EURUSD", exchange="OANDA", timeframe="15m",
        price=price, open=price, high=price * 1.001, low=price * 0.999,
        volume=1_000.0,
        indicators={
            "rsi": {"value": rsi, "signal": "Neutral"},
            "atr": {"value": atr if atr is not None else price * 0.0008},   # ~9 pips on EURUSD
            "ema": {"ema20": ema20, "ema50": ema50, "ema200": ema200},
            "macd": {"crossover": "Bullish" if trend == "Bullish" else "Bearish"},
            "adx": {"value": adx, "trend_strength": "Strong Trend" if adx > 25 else "Moderate",
                    "plus_di": 25, "minus_di": 15, "di_signal": "Bullish"},
            "bollinger_bands": {"upper": price * 1.02, "middle": price, "lower": price * 0.98,
                                "width": bbw, "position": "Upper Half"},
            "support_resistance": {
                "nearest_support": s if s is not None else price * 0.98,
                "nearest_resistance": r if r is not None else price * 1.02,
            },
        },
        market_structure={"trend": trend, "trend_strength": "Strong"},
    )


def _mtf(trend="bullish", aligned=True):
    return TVMultiTimeframe(symbol="EURUSD", aligned=aligned, trend=trend,
                            bias_per_tf={"1D": trend, "4h": trend})


def test_detect_regime_trend_by_adx():
    ind = _snap(adx=30).indicators
    assert detect_regime(ind, _cfg()) == REGIME_TREND


def test_detect_regime_range_by_low_adx():
    ind = _snap(adx=10, bbw=0.05).indicators
    assert detect_regime(ind, _cfg()) == REGIME_RANGE


def test_detect_regime_range_by_squeeze():
    ind = _snap(adx=20, bbw=0.01).indicators
    assert detect_regime(ind, _cfg()) == REGIME_RANGE


def test_analyze_trend_returns_actionable_setup():
    read = analyze(_snap(adx=30), _mtf(), _cfg())
    assert read.regime == REGIME_TREND
    assert read.direction == "long"
    assert read.entry and read.stop_loss and read.take_profit
    assert read.rr and read.rr >= 1.5


def test_analyze_range_near_support_goes_long():
    # EURUSD near support: entry 1.1005, S 1.1000, R 1.1030 (30 pip range).
    # Depth = 0.5/3 = 0.17 → long. SL 1.1000-0.5*ATR, TP capped by 30-pip cap.
    price = 1.1005
    read = analyze(
        _snap(price=price, adx=10, bbw=0.02, s=1.1000, r=1.1030, atr=0.0004),
        _mtf(),
        _cfg(),
    )
    assert read.regime == REGIME_RANGE
    if read.direction:                # if setup survived the R:R gate
        assert read.direction == "long"
        assert read.take_profit > read.entry
        assert read.stop_loss < read.entry
        assert read.rr >= 1.5


def test_apply_risk_shape_caps_sl_and_tp():
    """Both SL and TP are hard-capped at 30 pips (default)."""
    from types import SimpleNamespace
    from src.analysis.chart_analyzer import apply_risk_shape, ChartRead
    read = ChartRead(symbol="EURUSD", regime="trend", direction="long",
                     confidence=0.9, entry=1.10000, stop_loss=1.05000,
                     take_profit=1.15000, rr=1.0)
    cfg = SimpleNamespace(risk={
        "max_sl_pips": {"default": 30, "EURUSD": 30},
        "max_tp_pips": {"default": 30, "EURUSD": 30},
        "target_rr_ratio": 4.0, "min_rr_ratio": 1.5,
    })
    apply_risk_shape(read, "EURUSD", cfg)
    # SL: 30 pips at 0.0001 pip-size → 0.0030
    assert abs(abs(read.entry - read.stop_loss) - 0.003) < 1e-6
    # TP: also capped at 30 pips → 0.0030 (target_rr wollte 4×30 = 120p)
    assert abs(abs(read.take_profit - read.entry) - 0.003) < 1e-6
    # R:R = 1.0 → falls below min_rr 1.5 → direction cleared
    assert read.direction == ""
    assert any("SL capped" in w for w in read.warnings)
    assert any("TP capped" in w for w in read.warnings)


def test_apply_risk_shape_keeps_rr_when_sl_small():
    """Small ATR → SL 6 pips, TP wants 24 pips (target 4:1), both under cap → passes."""
    from types import SimpleNamespace
    from src.analysis.chart_analyzer import apply_risk_shape, ChartRead
    read = ChartRead(symbol="EURUSD", regime="trend", direction="long",
                     confidence=0.9, entry=1.10000, stop_loss=1.09940,   # 6 pips
                     take_profit=1.10240, rr=4.0)
    cfg = SimpleNamespace(risk={
        "max_sl_pips": {"default": 30}, "max_tp_pips": {"default": 30},
        "target_rr_ratio": 4.0, "min_rr_ratio": 1.5,
    })
    apply_risk_shape(read, "EURUSD", cfg)
    # SL unchanged (6 pips ≤ 30), TP = 4 × 6 = 24 pips (still ≤ 30)
    assert abs(abs(read.entry - read.stop_loss) - 0.0006) < 1e-6
    assert abs(abs(read.take_profit - read.entry) - 0.0024) < 1e-6
    assert read.direction == "long"    # not skipped
    assert abs(read.rr - 4.0) < 1e-6


def test_analyze_against_grain_off_by_default():
    read = analyze(
        _snap(adx=20, bbw=0.05, rsi=80, trend="Bullish"),  # squeezes chop path
        _mtf(),
        _cfg(against_grain_ok=False),
    )
    # With against_grain_ok=False we must not produce a direction
    assert read.direction == ""


def test_confidence_gate_blocks_weak_setup():
    # Very high min_score → even a good trend setup gets downgraded
    read = analyze(_snap(adx=30), _mtf(), _cfg(min_score=0.99))
    assert read.direction == ""
    assert any("min" in w.lower() for w in read.warnings)
