"""Tests for the tradingview-ta direct fallback in TradingViewFeed.

The MCP wrapper's ``EXCHANGE_SCREENER`` map defaults every unknown exchange
to ``crypto``, which silently drops Gold and FX symbols. When that happens
the feed must fall back to a direct ``tradingview-ta`` call using the right
screener for the (symbol, exchange) pair.
"""
from src.data.tradingview_feed import _screener_for


def test_screener_metals_route_to_cfd():
    assert _screener_for("XAUUSD", "OANDA") == "cfd"
    assert _screener_for("XAGUSD", "OANDA") == "cfd"
    assert _screener_for("XPTUSD", "OANDA") == "cfd"


def test_screener_fx_pairs_route_to_forex():
    assert _screener_for("EURUSD", "OANDA") == "forex"
    assert _screener_for("GBPJPY", "OANDA") == "forex"
    assert _screener_for("USDCAD", "FX_IDC") == "forex"


def test_screener_crypto_by_exchange():
    assert _screener_for("BTCUSDT", "BINANCE") == "crypto"
    assert _screener_for("ETHUSDT", "COINBASE") == "crypto"


def test_screener_crypto_by_symbol_suffix():
    # Some symbols land on an exchange we don't recognise — still crypto.
    assert _screener_for("SOLUSDT", "UNKNOWNEX") == "crypto"
    assert _screener_for("USDCUSDC", "UNKNOWNEX") == "crypto"


def test_screener_falls_back_to_cfd_for_indices_or_odd_symbols():
    assert _screener_for("SPX500", "OANDA") == "cfd"
    assert _screener_for("US30", "OANDA") == "cfd"
