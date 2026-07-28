"""TradingView data feed — 24/7 markets via the TradingView MCP.

Wraps the ``tradingview-mcp-server`` package's underlying service functions
(`analyze_coin`, `run_multi_timeframe_analysis`, `get_bitcoin_market_pulse`,
`get_price`) and normalises their output into the shape the Trading-KI
signal engine expects.

Two important design points:

1. **Zero-network fallback.** When the ``tradingview_mcp`` package (or the
   ``tradingview_ta`` upstream it uses) is not importable we transparently
   fall back to a deterministic mock. Tests and offline paper trading keep
   working; the same code path is used in production.

2. **No OHLC download.** The MCP does not ship raw historical OHLC — it
   returns TradingView's pre-computed indicators for the latest bar plus a
   multi-timeframe context. That is enough for the ``tv_*`` signal
   detectors, so we skip the pandas-heavy indicator recomputation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from loguru import logger

try:  # optional, network-bound
    from tradingview_mcp.core.services.screener_service import (  # type: ignore
        analyze_coin as _tv_analyze_coin,
        run_multi_timeframe_analysis as _tv_run_mtf,
    )
    from tradingview_mcp.core.services.yahoo_finance_service import (  # type: ignore
        get_price as _tv_get_price,
    )
    try:
        from tradingview_mcp.core.services.bitcoin_market_service import (  # type: ignore
            get_bitcoin_market_pulse as _tv_get_btc_pulse,
        )
    except Exception:  # pragma: no cover
        _tv_get_btc_pulse = None  # type: ignore
    _TV_AVAILABLE = True
except Exception as e:  # ImportError / any upstream failure
    _tv_analyze_coin = None  # type: ignore
    _tv_run_mtf = None  # type: ignore
    _tv_get_price = None  # type: ignore
    _tv_get_btc_pulse = None  # type: ignore
    _TV_AVAILABLE = False
    _TV_IMPORT_ERROR = e

# Direct tradingview-ta path — a fallback when the MCP wrapper's screener
# mapping drops Gold and FX symbols into the crypto scanner and gets nothing
# back. The MCP wrapper is a nice-to-have; tradingview-ta is what actually
# talks to TradingView.
try:  # optional
    from tradingview_ta import TA_Handler as _TA_Handler  # type: ignore
    from tradingview_ta import Interval as _TA_Interval  # type: ignore
    _TA_AVAILABLE = True
except Exception:  # pragma: no cover
    _TA_Handler = None  # type: ignore
    _TA_Interval = None  # type: ignore
    _TA_AVAILABLE = False

_TA_INTERVAL_MAP = {
    "1m":  "INTERVAL_1_MINUTE",
    "5m":  "INTERVAL_5_MINUTES",
    "15m": "INTERVAL_15_MINUTES",
    "30m": "INTERVAL_30_MINUTES",
    "1h":  "INTERVAL_1_HOUR",
    "2h":  "INTERVAL_2_HOURS",
    "4h":  "INTERVAL_4_HOURS",
    "1D":  "INTERVAL_1_DAY",
    "1W":  "INTERVAL_1_WEEK",
    "1M":  "INTERVAL_1_MONTH",
}


def _screener_for(symbol: str, exchange: str) -> str:
    """Pick the right TradingView screener for (symbol, exchange).

    TradingView's scanner is partitioned:
      * ``crypto`` for tokens on Binance / Coinbase / etc.
      * ``forex``  for 6-letter FX pairs (EURUSD, GBPUSD, …)
      * ``cfd``    for metals & CFDs (XAUUSD, XAGUSD, WTIUSD, indices)

    The MCP wrapper drops everything unknown into ``crypto`` — that's why
    XAUUSD@OANDA silently returns empty. Getting this right per-symbol
    is what unlocks real Gold + FX data.
    """
    e = exchange.upper()
    s = symbol.upper()
    if e in ("BINANCE", "BINANCEUS", "COINBASE", "KRAKEN", "BITSTAMP",
             "BITFINEX", "OKX", "BYBIT") or s.endswith("USDT") or s.endswith("USDC"):
        return "crypto"
    if s.startswith("XAU") or s.startswith("XAG") or s.startswith("XPT") or s.startswith("XPD"):
        return "cfd"
    # Standard 6-letter FX pair — EURUSD, GBPJPY, etc.
    if len(s) == 6 and s.isalpha():
        return "forex"
    return "cfd"


# ---------------------------------------------------------------------------
# Timeframe map — Trading-KI uses MT5-style tokens (H4/M15). Translate to
# TradingView-style ("4h", "15m") without breaking callers that pass either.
# ---------------------------------------------------------------------------
_TF_TO_TV = {
    "M1": "1m", "M5": "5m", "M15": "15m", "M30": "30m",
    "H1": "1h", "H4": "4h", "D1": "1D", "W1": "1W", "MN1": "1M",
    "1m": "1m", "5m": "5m", "15m": "15m", "30m": "30m",
    "1h": "1h", "4h": "4h", "1D": "1D", "1W": "1W", "1M": "1M",
}


def tf_to_tv(tf: str) -> str:
    return _TF_TO_TV.get(tf, tf)


# ---------------------------------------------------------------------------
# Normalised data classes
# ---------------------------------------------------------------------------
@dataclass
class SymbolInfo:
    """Compat shape with the MT5 feed for the position sizer & risk guards."""
    symbol: str
    bid: float
    ask: float
    spread_pips: float
    spread_pct: float
    point: float
    digits: int
    contract_size: float
    volume_min: float
    volume_step: float
    volume_max: float


@dataclass
class TVSnapshot:
    """One entry-timeframe read from TradingView."""
    symbol: str
    exchange: str
    timeframe: str
    price: float
    open: float
    high: float
    low: float
    volume: float | None
    # Pre-computed indicator bundle from TradingView's screener.
    indicators: dict[str, Any] = field(default_factory=dict)
    market_structure: dict[str, Any] = field(default_factory=dict)
    tf_context: dict[str, Any] = field(default_factory=dict)
    tv_recommendation: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    as_of: datetime = field(default_factory=lambda: datetime.now(tz=timezone.utc))


@dataclass
class TVMultiTimeframe:
    symbol: str
    aligned: bool
    trend: str            # "bullish" | "bearish" | "mixed"
    bias_per_tf: dict[str, str] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Feed
# ---------------------------------------------------------------------------
class TradingViewFeed:
    """Data feed backed by the TradingView MCP server."""

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self._exchange_map: dict[str, str] = dict(
            cfg.raw.get("data", {}).get("tradingview_exchanges") or {}
        )
        self._connected = False

    # ---- lifecycle ---------------------------------------------------------
    def connect(self) -> None:
        if not _TV_AVAILABLE:
            logger.warning(
                "tradingview_mcp not importable ({!r}); using mock TradingView "
                "responses. Install `pip install tradingview-mcp-server` for "
                "real data.".format(_TV_IMPORT_ERROR)
            )
        self._connected = True

    def shutdown(self) -> None:
        self._connected = False

    # ---- lookups -----------------------------------------------------------
    def exchange_for(self, symbol: str) -> str:
        return self._exchange_map.get(symbol, "BINANCE")

    # ---- public API used by the engine ------------------------------------
    def snapshot(self, symbol: str, timeframe: str) -> TVSnapshot:
        """Return one entry-timeframe read from TradingView.

        Order of attempts:
          1. tradingview-mcp wrapper (rich indicators, MTF context)
          2. tradingview-ta direct (works when the wrapper's screener map is
             wrong — critical for Gold / FX)
          3. deterministic mock so paper trading keeps working offline
        """
        exchange = self.exchange_for(symbol)
        tv_tf = tf_to_tv(timeframe)
        if _TV_AVAILABLE and _tv_analyze_coin is not None:
            try:
                raw = _tv_analyze_coin(symbol, exchange, tv_tf)  # type: ignore[misc]
                if isinstance(raw, dict) and "error" not in raw:
                    return _snapshot_from_tv(symbol, exchange, tv_tf, raw)
                logger.debug(f"{symbol}: MCP wrapper returned {raw!r}, trying tradingview-ta direct")
            except Exception as e:  # pragma: no cover — network
                logger.warning(f"{symbol}: MCP wrapper failed: {e!r}")
        # Fallback: tradingview-ta direct with the correct screener.
        if _TA_AVAILABLE:
            snap = _snapshot_via_ta(symbol, exchange, tv_tf)
            if snap is not None:
                return snap
        return _mock_snapshot(symbol, exchange, tv_tf)

    def multi_timeframe(self, symbol: str) -> TVMultiTimeframe:
        exchange = self.exchange_for(symbol)
        if _TV_AVAILABLE and _tv_run_mtf is not None:
            try:
                from tradingview_mcp.core.utils.validators import (  # type: ignore
                    normalize_tradingview_symbol,
                )
                full = normalize_tradingview_symbol(symbol, exchange)
                raw = _tv_run_mtf(full, exchange)  # type: ignore[misc]
                if isinstance(raw, dict) and "error" not in raw:
                    return _mtf_from_tv(symbol, raw)
            except Exception as e:  # pragma: no cover — network
                logger.warning(f"{symbol}: TV mtf failed: {e!r}")
        return _mock_mtf(symbol)

    def bitcoin_pulse(self) -> dict[str, Any]:
        if _TV_AVAILABLE and _tv_get_btc_pulse is not None:
            try:
                return _tv_get_btc_pulse()  # type: ignore[misc]
            except Exception as e:  # pragma: no cover
                logger.debug(f"BTC pulse failed: {e!r}")
        return {
            "bitcoin": {"price": 65_000.0, "change_24h_pct": 0.0},
            "dominance": {"btc_pct": 52.0, "eth_pct": 15.0},
            "assessment": {"label": "NEUTRAL", "reasoning": "mock — MCP offline"},
        }

    def price(self, symbol: str) -> float:
        if _TV_AVAILABLE and _tv_get_price is not None:
            try:
                normalized = _yahoo_symbol(symbol)
                data = _tv_get_price(normalized)  # type: ignore[misc]
                if isinstance(data, dict) and data.get("price") is not None:
                    return float(data["price"])
            except Exception as e:  # pragma: no cover
                logger.debug(f"{symbol}: yahoo price failed: {e!r}")
        # Fallback to snapshot price
        return self.snapshot(symbol, self.cfg.timeframes["entry"]).price

    def symbol_info(self, symbol: str) -> SymbolInfo:
        """Build a synthetic MT5-shaped SymbolInfo from TV data."""
        snap = self.snapshot(symbol, self.cfg.timeframes["entry"])
        price = float(snap.price) if snap.price else 1.0
        # Rough tick size heuristic: crypto → 2 digits, JPY-quoted → 3, else 5.
        if symbol.endswith("USDT") or symbol in ("XAUUSD", "XAGUSD"):
            digits = 2
        elif "JPY" in symbol:
            digits = 3
        else:
            digits = 5
        point = 10 ** -digits
        # Spread heuristic: apply per-symbol %-cap divided by 2 (buy-side)
        pct_map = self.cfg.risk.get("max_spread_pct") or {}
        default_pct = float(pct_map.get("default", 0.10))
        spread_pct = float(pct_map.get(symbol, default_pct)) * 0.5
        half_spread_price = price * spread_pct / 100.0
        bid = price - half_spread_price
        ask = price + half_spread_price
        pip_size = 10 * point if digits in (3, 5) else point
        spread_pips = (ask - bid) / pip_size if pip_size else 0.0

        return SymbolInfo(
            symbol=symbol,
            bid=bid,
            ask=ask,
            spread_pips=spread_pips,
            spread_pct=(ask - bid) / price * 100.0 if price else 0.0,
            point=point,
            digits=digits,
            contract_size=1.0 if symbol.endswith("USDT") else (
                100.0 if symbol in ("XAUUSD", "XAGUSD") else 100_000.0
            ),
            volume_min=0.001 if symbol.endswith("USDT") else 0.01,
            volume_step=0.001 if symbol.endswith("USDT") else 0.01,
            volume_max=1000.0,
        )

    # ---- compat with the old feed interface -------------------------------
    def bars(self, symbol: str, timeframe: str, n: int = 500):  # noqa: ARG002
        """Return a very thin OHLC frame reconstructed from the TV snapshot.

        The legacy detectors need a pandas DataFrame; we synthesise a single
        row so they can still run without hitting mt5. Prefer the ``tv_*``
        detectors for real work.
        """
        import pandas as pd
        snap = self.snapshot(symbol, timeframe)
        idx = pd.date_range(end=pd.Timestamp.utcnow(), periods=1, freq="15min")
        return pd.DataFrame(
            {
                "open": [snap.open],
                "high": [snap.high],
                "low": [snap.low],
                "close": [snap.price],
                "volume": [snap.volume or 0.0],
            },
            index=idx,
        )

    def server_time(self) -> datetime:
        return datetime.now(tz=timezone.utc)


# ---------------------------------------------------------------------------
# Adapters
# ---------------------------------------------------------------------------
def _snapshot_from_tv(symbol: str, exchange: str, timeframe: str, raw: dict) -> TVSnapshot:
    price = float(raw.get("price") or raw.get("close") or 0.0)
    extended = raw.get("extended_indicators") or {}
    indicators = raw.get("indicators") or raw.get("raw_indicators") or {}
    tf_context = raw.get("timeframe_context") or {}
    market_structure = (extended.get("market_structure") if isinstance(extended, dict) else {}) or {}
    tv_reco = (extended.get("tv_recommendation") if isinstance(extended, dict) else {}) or {}

    return TVSnapshot(
        symbol=symbol,
        exchange=exchange,
        timeframe=timeframe,
        price=price,
        open=float(indicators.get("open", price) or price),
        high=float(indicators.get("high", price) or price),
        low=float(indicators.get("low", price) or price),
        volume=indicators.get("volume"),
        indicators=extended if isinstance(extended, dict) else {},
        market_structure=market_structure,
        tf_context=tf_context,
        tv_recommendation=tv_reco,
        raw=raw,
    )


def _mtf_from_tv(symbol: str, raw: dict) -> TVMultiTimeframe:
    per_tf = {}
    trends = []
    for tf in ("1W", "1D", "4h", "1h", "15m"):
        block = raw.get(tf) or raw.get(tf.upper()) or raw.get(tf.lower())
        if not isinstance(block, dict):
            continue
        bias = (block.get("bias") or block.get("recommendation") or "").lower()
        if bias:
            per_tf[tf] = bias
            trends.append(bias)
    if not trends:
        return TVMultiTimeframe(symbol=symbol, aligned=False, trend="mixed", raw=raw)
    bull = sum(1 for b in trends if "bull" in b or "buy" in b or "up" in b)
    bear = sum(1 for b in trends if "bear" in b or "sell" in b or "down" in b)
    total = len(trends)
    if bull >= total - 1 and bull > bear:
        return TVMultiTimeframe(symbol=symbol, aligned=True, trend="bullish", bias_per_tf=per_tf, raw=raw)
    if bear >= total - 1 and bear > bull:
        return TVMultiTimeframe(symbol=symbol, aligned=True, trend="bearish", bias_per_tf=per_tf, raw=raw)
    return TVMultiTimeframe(symbol=symbol, aligned=False, trend="mixed", bias_per_tf=per_tf, raw=raw)


def _yahoo_symbol(symbol: str) -> str:
    """Map Trading-KI symbol → Yahoo Finance symbol."""
    if symbol.endswith("USDT"):
        # BTCUSDT → BTC-USD
        return f"{symbol[:-4]}-USD"
    if symbol in ("XAUUSD", "XAGUSD"):
        return {"XAUUSD": "GC=F", "XAGUSD": "SI=F"}[symbol]
    if len(symbol) == 6 and symbol.isalpha():
        return f"{symbol}=X"
    return symbol


# ---------------------------------------------------------------------------
# Direct tradingview-ta adapter — the real workhorse when the MCP wrapper's
# screener mapping is wrong (Gold, FX, Silver).
# ---------------------------------------------------------------------------
def _snapshot_via_ta(symbol: str, exchange: str, timeframe: str) -> TVSnapshot | None:
    """Fetch a snapshot via tradingview-ta directly. Returns None on failure."""
    if not _TA_AVAILABLE:
        return None
    tv_interval_name = _TA_INTERVAL_MAP.get(timeframe, "INTERVAL_1_HOUR")
    interval = getattr(_TA_Interval, tv_interval_name)
    screener = _screener_for(symbol, exchange)
    try:
        handler = _TA_Handler(symbol=symbol, screener=screener,
                              exchange=exchange, interval=interval)
        analysis = handler.get_analysis()
    except Exception as e:
        logger.debug(f"{symbol}@{exchange}/{screener}: tradingview-ta failed: {e!r}")
        return None

    ind_raw = analysis.indicators or {}
    close = float(ind_raw.get("close") or 0.0)
    open_ = float(ind_raw.get("open") or close)
    high = float(ind_raw.get("high") or close)
    low = float(ind_raw.get("low") or close)
    volume = ind_raw.get("volume")

    rsi = ind_raw.get("RSI")
    ema20 = ind_raw.get("EMA20"); ema50 = ind_raw.get("EMA50")
    ema200 = ind_raw.get("EMA200"); ema9 = ind_raw.get("EMA9")
    macd_line = ind_raw.get("MACD.macd")
    macd_sig = ind_raw.get("MACD.signal")
    macd_hist = None
    macd_cross = ""
    if macd_line is not None and macd_sig is not None:
        macd_hist = float(macd_line) - float(macd_sig)
        macd_cross = "Bullish" if macd_hist > 0 else "Bearish"
    adx = ind_raw.get("ADX")
    plus_di = ind_raw.get("ADX+DI")
    minus_di = ind_raw.get("ADX-DI")
    bb_upper = ind_raw.get("BB.upper")
    bb_lower = ind_raw.get("BB.lower")
    bb_width = None
    if bb_upper and bb_lower and close:
        bb_width = (float(bb_upper) - float(bb_lower)) / float(close)
    piv_s1 = ind_raw.get("Pivot.M.Classic.S1")
    piv_r1 = ind_raw.get("Pivot.M.Classic.R1")
    atr = ind_raw.get("ATR") or (close * 0.005)

    reco = (analysis.summary or {}).get("RECOMMENDATION", "")
    mv_reco = (analysis.moving_averages or {}).get("RECOMMENDATION", "")
    osc_reco = (analysis.oscillators or {}).get("RECOMMENDATION", "")

    body = close - open_
    if body > 0:
        candle_type = "Bullish"
    elif body < 0:
        candle_type = "Bearish"
    else:
        candle_type = "Doji"
    rng = max(high - low, 1e-9)
    body_ratio = abs(body) / rng
    trend = "Bullish" if reco.startswith("BUY") or reco.startswith("STRONG_BUY") else \
            "Bearish" if reco.startswith("SELL") or reco.startswith("STRONG_SELL") else "Neutral"

    indicators = {
        "rsi": {"value": rsi} if rsi is not None else {},
        "atr": {"value": float(atr)} if atr else {},
        "ema": {k: v for k, v in
                (("ema9", ema9), ("ema20", ema20), ("ema50", ema50), ("ema200", ema200))
                if v is not None},
        "macd": {"macd_line": macd_line, "signal_line": macd_sig,
                 "histogram": macd_hist, "crossover": macd_cross}
                if macd_line is not None else {},
        "adx": {"value": adx, "plus_di": plus_di, "minus_di": minus_di,
                "trend_strength": "Strong Trend" if (adx or 0) >= 25 else "Moderate"}
                if adx is not None else {},
        "bollinger_bands": {"upper": bb_upper, "lower": bb_lower,
                            "width": bb_width, "position": ""}
                            if bb_upper and bb_lower else {},
        "support_resistance": {"nearest_support": piv_s1, "nearest_resistance": piv_r1}
                              if piv_s1 and piv_r1 else {},
    }
    return TVSnapshot(
        symbol=symbol, exchange=exchange, timeframe=timeframe,
        price=close, open=open_, high=high, low=low, volume=volume,
        indicators=indicators,
        market_structure={
            "trend": trend,
            "trend_strength": "Strong" if "STRONG" in reco else "Moderate",
            "candle": {"type": candle_type, "body_ratio": body_ratio,
                       "strength": "Strong" if body_ratio >= 0.6 else "Moderate"},
        },
        tv_recommendation={
            "overall_signal": reco.replace("_", " ").title() if reco else "",
            "ma_signal": mv_reco.replace("_", " ").title() if mv_reco else "",
            "oscillators_signal": osc_reco.replace("_", " ").title() if osc_reco else "",
        },
        raw={"source": "tradingview-ta", "screener": screener,
             "summary": analysis.summary},
    )


# ---------------------------------------------------------------------------
# Mock adapters — used when tradingview_mcp cannot be imported
# ---------------------------------------------------------------------------
def _mock_snapshot(symbol: str, exchange: str, timeframe: str) -> TVSnapshot:
    """Deterministic pseudo-data with realistic indicator shapes."""
    seed = abs(hash((symbol, timeframe))) & 0xFFFFFFFF
    price = {
        "BTCUSDT": 65_000.0, "ETHUSDT": 3_400.0, "SOLUSDT": 145.0,
        "BNBUSDT": 580.0, "XRPUSDT": 0.53, "ADAUSDT": 0.42,
        "XAUUSD": 2_350.0, "XAGUSD": 30.0,
        "EURUSD": 1.10, "GBPUSD": 1.27, "USDJPY": 155.0,
    }.get(symbol, 100.0)
    wobble = ((seed % 200) - 100) / 100.0 * price * 0.01
    close = price + wobble
    ema9 = close * 1.001
    ema20 = close * 0.999
    ema50 = close * 0.997
    ema200 = close * 0.99
    rsi = 55.0 + (seed % 40) - 20  # 35..75
    atr = close * 0.01
    return TVSnapshot(
        symbol=symbol,
        exchange=exchange,
        timeframe=timeframe,
        price=close,
        open=close * 0.999,
        high=close * 1.002,
        low=close * 0.998,
        volume=1_000.0,
        indicators={
            "rsi": {"value": rsi, "signal": "Neutral"},
            "atr": {"value": atr, "percent_of_price": 1.0, "volatility": "Medium"},
            "ema": {"ema9": ema9, "ema20": ema20, "ema50": ema50, "ema200": ema200,
                    "signals": []},
            "macd": {"macd_line": 0.1, "signal_line": 0.05, "histogram": 0.05,
                     "crossover": "Bullish"},
            "adx": {"value": 24.0, "trend_strength": "Moderate",
                    "plus_di": 22.0, "minus_di": 18.0,
                    "di_signal": "Bullish (+DI > -DI)"},
            "bollinger_bands": {
                "upper": close * 1.02, "middle": close, "lower": close * 0.98,
                "width": 0.04, "squeeze": False, "position": "Upper Half",
            },
            "support_resistance": {
                "nearest_support": close * 0.98,
                "nearest_resistance": close * 1.02,
                "distance_to_support_pct": 2.0,
                "distance_to_resistance_pct": 2.0,
            },
        },
        market_structure={
            "trend": "Bullish" if rsi >= 50 else "Bearish",
            "trend_strength": "Moderate",
            "momentum_aligned": True,
            "candle": {"type": "Bullish", "body_ratio": 0.6, "strength": "Moderate"},
        },
        tf_context={
            "bias": "Bullish" if rsi >= 50 else "Bearish",
            "bias_reasons": ["mock bias"],
            "advice": "mock — MCP offline",
        },
        tv_recommendation={
            "overall": 0.3, "overall_signal": "Buy",
            "moving_averages": 0.4, "ma_signal": "Buy",
            "oscillators": 0.15, "oscillators_signal": "Buy",
        },
        raw={"mock": True},
    )


def _mock_mtf(symbol: str) -> TVMultiTimeframe:
    return TVMultiTimeframe(
        symbol=symbol,
        aligned=True,
        trend="bullish",
        bias_per_tf={"1W": "bullish", "1D": "bullish", "4h": "bullish", "1h": "neutral", "15m": "bullish"},
        raw={"mock": True},
    )


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------
def build_feed(cfg):
    """Return the feed configured under ``data.source``.

    Falls back to the mock TradingView feed if the requested source cannot be
    initialised (missing package on the current OS, missing credentials, …).
    """
    source = (cfg.raw.get("data") or {}).get("source", "tradingview_mcp")
    if source == "mt5":
        # Preserve the legacy MT5 path — same builder as before.
        from .mt5_feed import build_feed as _mt5_build
        return _mt5_build(cfg)
    if source == "mock":
        from .mt5_feed import MockFeed
        return MockFeed(cfg)
    return TradingViewFeed(cfg)
