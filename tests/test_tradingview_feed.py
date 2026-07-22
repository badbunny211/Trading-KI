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
    # Default for FX+Gold focused build is OANDA
    assert feed.exchange_for("UNKNOWN") == "OANDA"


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


# ---- Yahoo intraday parser + cache ----------------------------------------
from src.data.tradingview_feed import _parse_yahoo_chart


def test_parse_yahoo_chart_extracts_series():
    payload = {
        "chart": {
            "result": [{
                "timestamp": [1_700_000_000, 1_700_000_060, 1_700_000_120],
                "indicators": {"quote": [{"close": [100.0, None, 100.5]}]},
            }],
        }
    }
    series = _parse_yahoo_chart(payload)
    # `None`-Closes werden gefiltert
    assert len(series) == 2
    assert series[0] == [1_700_000_000_000, 100.0]
    assert series[1] == [1_700_000_120_000, 100.5]


def test_parse_yahoo_chart_malformed_returns_empty():
    assert _parse_yahoo_chart({}) == []
    assert _parse_yahoo_chart({"chart": {"result": []}}) == []
    assert _parse_yahoo_chart({"chart": {"error": "nope"}}) == []


def test_intraday_series_caches_result(monkeypatch):
    cfg = _cfg()
    feed = TradingViewFeed(cfg)
    calls = {"n": 0}

    def fake_fetch(symbol):
        calls["n"] += 1
        return [[1_700_000_000_000, 1.10], [1_700_000_060_000, 1.101]]

    monkeypatch.setattr("src.data.tradingview_feed._fetch_yahoo_intraday", fake_fetch)
    a = feed.intraday_series("EURUSD")
    b = feed.intraday_series("EURUSD")
    assert a == b
    assert calls["n"] == 1        # zweiter Call kommt aus dem Cache
