"""Test der direkten tradingview_ta-Fallback-Route im TradingViewFeed.

Wir mocken TA_Handler damit der Test offline laeuft.
"""
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

from src.data.tradingview_feed import (
    TradingViewFeed, data_source_active, _ta_screener_for, _ta_candidates,
)


def _cfg():
    return SimpleNamespace(
        raw={
            "data": {"source": "tradingview_mcp",
                     "tradingview_exchanges": {"EURUSD": "OANDA", "XAUUSD": "OANDA"}},
            "risk": {"max_spread_pct": {"default": 0.10}},
            "dashboard": {"intraday_cache_seconds": 60},
        },
        symbols=["EURUSD"],
        timeframes={"trend": "4h", "entry": "15m"},
        trading_mode="paper",
        risk={"max_spread_pct": {"default": 0.10}},
    )


def test_screener_maps_fx_to_forex_metals_to_cfd():
    assert _ta_screener_for("OANDA", "EURUSD") == "forex"
    assert _ta_screener_for("OANDA", "XAUUSD") == "cfd"
    assert _ta_screener_for("BINANCE", "BTCUSDT") == "crypto"


def test_metal_candidates_include_alias_and_multiple_venues():
    cands = list(_ta_candidates("XAUUSD", "OANDA"))
    # Muss mindestens (GOLD, ...) und (XAUUSD, ...) enthalten mit mehreren venues
    symbols = {c[0] for c in cands}
    venues = {c[1] for c in cands}
    assert "GOLD" in symbols and "XAUUSD" in symbols
    assert "OANDA" in venues
    assert len(cands) >= 4


def test_data_source_active_returns_valid_option():
    assert data_source_active() in ("tradingview_mcp", "tradingview_ta", "mock")


def test_feed_uses_ta_when_mcp_missing():
    """Wenn MCP-analyze_coin None ist, soll _snapshot_via_ta genutzt werden."""
    cfg = _cfg()
    feed = TradingViewFeed(cfg)
    feed.connect()

    # Gemockter tradingview_ta-Snapshot mit realistischen Werten
    fake_snap = SimpleNamespace(
        symbol="EURUSD", exchange="OANDA", timeframe="15m",
        price=1.10500, open=1.10480, high=1.10520, low=1.10460, volume=1000.0,
        indicators={
            "rsi": {"value": 55.0, "signal": "Neutral"},
            "atr": {"value": 0.0009, "percent_of_price": 0.08, "volatility": "Low"},
            "ema": {"ema9": 1.105, "ema20": 1.1049, "ema50": 1.1045, "ema200": 1.1030, "signals": []},
            "macd": {"macd_line": 0.0002, "signal_line": 0.0001, "histogram": 0.0001, "crossover": "Bullish"},
            "adx": {"value": 28, "trend_strength": "Strong Trend"},
            "bollinger_bands": {"upper": 1.1060, "middle": 1.1050, "lower": 1.1040, "width": 0.002, "position": "Upper Half"},
            "support_resistance": {"nearest_support": 1.1040, "nearest_resistance": 1.1060},
        },
        market_structure={"trend": "Bullish", "trend_strength": "Strong Trend"},
        tf_context={"bias": "Bullish"}, tv_recommendation={"overall_signal": "BUY"},
        raw={"source": "tradingview_ta"}, as_of=None,
    )

    with patch("src.data.tradingview_feed._tv_analyze_coin", None), \
         patch("src.data.tradingview_feed._TV_TA_AVAILABLE", True), \
         patch("src.data.tradingview_feed._snapshot_via_ta", return_value=fake_snap) as mock_ta:
        snap = feed.snapshot("EURUSD", "15m")
        assert mock_ta.called
        assert snap.price == 1.10500
        assert feed.last_source == "tradingview_ta"
        assert feed.last_fetch_ok is True


def test_feed_falls_back_to_mock_when_all_live_paths_fail():
    cfg = _cfg()
    feed = TradingViewFeed(cfg)
    feed.connect()
    with patch("src.data.tradingview_feed._tv_analyze_coin", None), \
         patch("src.data.tradingview_feed._TV_TA_AVAILABLE", True), \
         patch("src.data.tradingview_feed._snapshot_via_ta", return_value=None):
        snap = feed.snapshot("EURUSD", "15m")
        assert snap is not None
        # Mock ist deterministisch — er liefert einen definierten EURUSD-Preis
        assert feed.last_source == "mock"
        assert feed.last_fetch_ok is False
