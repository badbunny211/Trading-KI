"""Tests for the TradingView feed adapter (mock path — no network)."""
from types import SimpleNamespace

from src.data.tradingview_feed import (
    TradingViewFeed,
    tf_to_tv,
    build_feed,
    _mock_snapshot,
    _mock_mtf,
)


def _cfg(source="tradingview_mcp", **overrides):
    base = {
        "data": {
            "source": source,
            "tradingview_exchanges": {"BTCUSDT": "BINANCE", "EURUSD": "OANDA"},
        },
        "risk": {"max_spread_pct": {"default": 0.10, "BTCUSDT": 0.05}},
    }
    base.update(overrides)
    cfg = SimpleNamespace(
        raw=base,
        symbols=["BTCUSDT"],
        timeframes={"trend": "4h", "entry": "15m"},
        trading_mode="paper",
        risk=base["risk"],
    )
    return cfg


def test_tf_to_tv_translation():
    assert tf_to_tv("M15") == "15m"
    assert tf_to_tv("H4") == "4h"
    assert tf_to_tv("1D") == "1D"
    # Passthrough for already-TV tokens
    assert tf_to_tv("15m") == "15m"


def test_mock_snapshot_shape():
    snap = _mock_snapshot("BTCUSDT", "BINANCE", "15m")
    assert snap.symbol == "BTCUSDT"
    assert snap.price > 0
    assert "rsi" in snap.indicators
    assert snap.indicators["rsi"]["value"] > 0
    assert snap.market_structure["trend"] in ("Bullish", "Bearish")
    assert snap.tv_recommendation["overall_signal"] in ("Buy", "Sell", "Neutral", "Strong Buy", "Strong Sell")


def test_mock_mtf_alignment():
    mtf = _mock_mtf("BTCUSDT")
    assert mtf.aligned
    assert mtf.trend in ("bullish", "bearish")
    assert "1D" in mtf.bias_per_tf


def test_feed_exchange_lookup():
    cfg = _cfg()
    feed = TradingViewFeed(cfg)
    assert feed.exchange_for("BTCUSDT") == "BINANCE"
    assert feed.exchange_for("EURUSD") == "OANDA"
    assert feed.exchange_for("UNKNOWN") == "BINANCE"


def test_feed_symbol_info_synthesises_from_snapshot():
    cfg = _cfg()
    feed = TradingViewFeed(cfg)
    feed.connect()
    info = feed.symbol_info("BTCUSDT")
    assert info.bid < info.ask
    assert info.spread_pct > 0
    assert info.spread_pct <= 0.0501        # respects per-symbol cap (fp tolerance)
    assert info.digits == 2


def test_build_feed_selects_tv_by_default():
    cfg = _cfg()
    feed = build_feed(cfg)
    assert isinstance(feed, TradingViewFeed)


def test_build_feed_falls_back_to_mock_on_mock_source():
    cfg = _cfg(source="mock")
    feed = build_feed(cfg)
    # MockFeed lives in mt5_feed
    assert feed.__class__.__name__ == "MockFeed"
