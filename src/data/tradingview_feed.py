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

import json
import time as _time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from loguru import logger

# ---------------------------------------------------------------------------
# Data source detection — drei Stufen:
#   1. tradingview_mcp (voll: TA + MTF + BTC pulse)
#   2. tradingview_ta  (direkt: TA-Indikatoren pro Timeframe, keine MCP noetig)
#   3. mock            (deterministisch, nur fuer Offline-Tests)
# Wir waehlen automatisch das beste verfuegbare.
# ---------------------------------------------------------------------------
_TV_IMPORT_ERROR: Exception | None = None
_TV_SOURCE = "mock"

# Stufe 1: MCP-Wrapper
try:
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
    _TV_SOURCE = "tradingview_mcp"
except Exception as e:
    _tv_analyze_coin = None  # type: ignore
    _tv_run_mtf = None  # type: ignore
    _tv_get_price = None  # type: ignore
    _tv_get_btc_pulse = None  # type: ignore
    _TV_IMPORT_ERROR = e

# Stufe 2: tradingview_ta direkt (leichter Fallback)
try:
    from tradingview_ta import TA_Handler, Interval  # type: ignore
    _TV_TA_AVAILABLE = True
    if _TV_SOURCE == "mock":
        _TV_SOURCE = "tradingview_ta"
except Exception as e:
    TA_Handler = None  # type: ignore
    Interval = None  # type: ignore
    _TV_TA_AVAILABLE = False
    if _TV_IMPORT_ERROR is None:
        _TV_IMPORT_ERROR = e


_TV_AVAILABLE = _TV_SOURCE != "mock"


def data_source_active() -> str:
    """Which TradingView backend the feed is currently talking to."""
    return _TV_SOURCE


# tradingview_ta Interval enum mapping
if _TV_TA_AVAILABLE:
    _TA_INTERVAL = {
        "1m":  Interval.INTERVAL_1_MINUTE,
        "5m":  Interval.INTERVAL_5_MINUTES,
        "15m": Interval.INTERVAL_15_MINUTES,
        "30m": Interval.INTERVAL_30_MINUTES,
        "1h":  Interval.INTERVAL_1_HOUR,
        "2h":  Interval.INTERVAL_2_HOURS,
        "4h":  Interval.INTERVAL_4_HOURS,
        "1D":  Interval.INTERVAL_1_DAY,
        "1W":  Interval.INTERVAL_1_WEEK,
        "1M":  Interval.INTERVAL_1_MONTH,
    }
else:
    _TA_INTERVAL = {}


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
        # Intraday cache: symbol -> (fetched_at_epoch, series)
        self._intraday_cache: dict[str, tuple[float, list[list[float]]]] = {}
        self._intraday_ttl = int(
            (cfg.raw.get("dashboard") or {}).get("intraday_cache_seconds", 60)
        )
        # Runtime data-source tracking (welche Quelle lieferte den letzten Snapshot)
        self._last_source: str = _TV_SOURCE
        self._last_fetch_ok: bool = False

    @property
    def last_source(self) -> str:
        return self._last_source

    @property
    def last_fetch_ok(self) -> bool:
        return self._last_fetch_ok

    # ---- lifecycle ---------------------------------------------------------
    def connect(self) -> None:
        if _TV_SOURCE == "tradingview_mcp":
            logger.info("TradingView data source: tradingview_mcp (voll)")
        elif _TV_SOURCE == "tradingview_ta":
            logger.info("TradingView data source: tradingview_ta (echte Live-Daten direkt)")
        else:
            logger.warning(
                "TradingView-Quellen nicht importierbar ({!r}). "
                "Fallback auf MOCK-Daten. Installiere `pip install tradingview-ta` "
                "fuer echte Live-Daten (kein API-Key noetig).".format(_TV_IMPORT_ERROR)
            )
        self._connected = True

    def shutdown(self) -> None:
        self._connected = False

    # ---- lookups -----------------------------------------------------------
    def exchange_for(self, symbol: str) -> str:
        return self._exchange_map.get(symbol, "OANDA")

    # ---- intraday history --------------------------------------------------
    def intraday_series(self, symbol: str) -> list[list[float]]:
        """Return today's 1-minute price series as list of ``[ts_ms, price]``.

        Data comes straight from Yahoo Finance's public chart endpoint
        (same URL used by ``tradingview_mcp``'s extended-hours service).
        Cached in-process for ``dashboard.intraday_cache_seconds`` so a
        5-minute poll across seven symbols doesn't hammer the endpoint.
        """
        now = _time.time()
        cached = self._intraday_cache.get(symbol)
        if cached and (now - cached[0]) < self._intraday_ttl:
            return cached[1]

        series = _fetch_yahoo_intraday(_yahoo_symbol(symbol))
        self._intraday_cache[symbol] = (now, series)
        return series

    # ---- public API used by the engine ------------------------------------
    def snapshot(self, symbol: str, timeframe: str) -> TVSnapshot:
        """Return one entry-timeframe read from TradingView (echt oder Mock)."""
        exchange = self.exchange_for(symbol)
        tv_tf = tf_to_tv(timeframe)
        # 1. MCP-Pfad (voll)
        if _tv_analyze_coin is not None:
            try:
                raw = _tv_analyze_coin(symbol, exchange, tv_tf)  # type: ignore[misc]
                if isinstance(raw, dict) and "error" not in raw:
                    self._last_source = "tradingview_mcp"; self._last_fetch_ok = True
                    return _snapshot_from_tv(symbol, exchange, tv_tf, raw)
                logger.debug(f"{symbol}: TV MCP upstream error, versuche tradingview_ta")
            except Exception as e:
                logger.warning(f"{symbol}: TV MCP analyze_coin failed: {e!r}")
        # 2. tradingview_ta direkt (echte Live-Daten ohne MCP)
        if _TV_TA_AVAILABLE:
            try:
                snap = _snapshot_via_ta(symbol, exchange, tv_tf)
                if snap is not None:
                    self._last_source = "tradingview_ta"; self._last_fetch_ok = True
                    return snap
            except Exception as e:
                logger.warning(f"{symbol}: tradingview_ta live fetch failed: {e!r}")
        # 3. Mock — nur wenn beide Live-Pfade fehlschlagen
        self._last_source = "mock"; self._last_fetch_ok = False
        return _mock_snapshot(symbol, exchange, tv_tf)

    def multi_timeframe(self, symbol: str) -> TVMultiTimeframe:
        exchange = self.exchange_for(symbol)
        if _tv_run_mtf is not None:
            try:
                from tradingview_mcp.core.utils.validators import (  # type: ignore
                    normalize_tradingview_symbol,
                )
                full = normalize_tradingview_symbol(symbol, exchange)
                raw = _tv_run_mtf(full, exchange)  # type: ignore[misc]
                if isinstance(raw, dict) and "error" not in raw:
                    return _mtf_from_tv(symbol, raw)
            except Exception as e:
                logger.warning(f"{symbol}: TV MCP mtf failed: {e!r}")
        # Fallback: tradingview_ta per Timeframe abfragen
        if _TV_TA_AVAILABLE:
            try:
                return _mtf_via_ta(symbol, exchange)
            except Exception as e:
                logger.warning(f"{symbol}: TV-TA mtf failed: {e!r}")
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


# ---------------------------------------------------------------------------
# tradingview_ta adapter — echte Live-Daten ohne MCP-Wrapper
# ---------------------------------------------------------------------------
def _ta_screener_for(exchange: str, symbol: str = "") -> str:
    """Map exchange → tradingview_ta screener bucket."""
    ex = (exchange or "").upper()
    sym = (symbol or "").upper()
    # Metals on OANDA sit under 'cfd', not 'forex'. But TVC hosts them as 'cfd' too.
    if sym in ("XAUUSD", "XAGUSD", "XAUEUR"):
        return "cfd"
    if ex in ("BINANCE", "KUCOIN", "BYBIT", "MEXC", "OKX", "COINBASE"):
        return "crypto"
    if ex in ("OANDA", "FX_IDC", "FOREXCOM", "SAXO", "PEPPERSTONE", "ICMARKETS"):
        return "forex"
    return "cfd"


_METAL_VENUES = ("OANDA", "TVC", "FX_IDC", "CAPITALCOM", "FOREXCOM")


def _ta_candidates(symbol: str, exchange: str):
    """Yield (symbol, exchange, screener) tuples to try in order for tradingview_ta.

    Fuer Metalle mehrere Venue-Fallbacks (OANDA → TVC → CAPITALCOM), fuer FX
    zuerst die konfigurierte Venue.
    """
    sym = symbol.upper()
    if sym in ("XAUUSD", "XAGUSD"):
        # Manche Venues verwenden GOLD/SILVER-Alias
        aliases = {"XAUUSD": ("GOLD", "XAUUSD"), "XAGUSD": ("SILVER", "XAGUSD")}
        for venue in _METAL_VENUES:
            for s in aliases[sym]:
                yield s, venue, "cfd"
    else:
        yield sym, exchange, _ta_screener_for(exchange, sym)


def _snapshot_via_ta(symbol: str, exchange: str, timeframe: str) -> "TVSnapshot | None":
    """Fetch echte TA-Indikatoren via ``tradingview_ta`` und in ``TVSnapshot``
    normalisieren — passt in dieselbe Form wie der MCP-Pfad. Fuer Metalle
    werden mehrere Venue-Alias-Kombinationen durchprobiert.
    """
    interval = _TA_INTERVAL.get(timeframe, _TA_INTERVAL.get("15m"))
    if interval is None:
        return None
    analysis = None
    last_err: Exception | None = None
    for sym_try, ex_try, screener in _ta_candidates(symbol, exchange):
        try:
            handler = TA_Handler(symbol=sym_try, exchange=ex_try,
                                 screener=screener, interval=interval)
            analysis = handler.get_analysis()
            if analysis and getattr(analysis, "indicators", None):
                break
        except Exception as e:
            last_err = e
            analysis = None
            continue
    if not analysis or not getattr(analysis, "indicators", None):
        if last_err:
            logger.debug(f"{symbol}: TA venue fallbacks exhausted — {last_err!r}")
        return None
    ind_raw = analysis.indicators
    close = float(ind_raw.get("close") or 0.0)
    if close <= 0:
        return None
    open_p = float(ind_raw.get("open") or close)
    high = float(ind_raw.get("high") or close)
    low = float(ind_raw.get("low") or close)

    # Structured indicators dict — same shape our downstream code expects
    def _rsi_signal(v):
        if v is None: return "Neutral"
        if v > 70: return "Overbought"
        if v < 30: return "Oversold"
        return "Neutral"

    rsi_v = ind_raw.get("RSI")
    atr_v = ind_raw.get("ATR")
    adx_v = ind_raw.get("ADX")
    ema9 = ind_raw.get("EMA9")
    ema20 = ind_raw.get("EMA20")
    ema50 = ind_raw.get("EMA50")
    ema200 = ind_raw.get("EMA200")
    macd_line = ind_raw.get("MACD.macd")
    macd_sig = ind_raw.get("MACD.signal")
    bb_up = ind_raw.get("BB.upper")
    bb_lo = ind_raw.get("BB.lower")
    sma20 = ind_raw.get("SMA20")

    macd_cross = "Neutral"
    if macd_line is not None and macd_sig is not None:
        macd_cross = "Bullish" if macd_line > macd_sig else "Bearish"
    bbw = None
    if bb_up and bb_lo and sma20:
        try:
            bbw = (bb_up - bb_lo) / sma20
        except Exception:
            bbw = None
    bb_pos = "Unknown"
    if close and bb_up and bb_lo:
        if close > bb_up: bb_pos = "Above Upper Band"
        elif close < bb_lo: bb_pos = "Below Lower Band"
        elif sma20 and close > sma20: bb_pos = "Upper Half"
        else: bb_pos = "Lower Half"

    # Pivot-based S/R (Classic pivots come out of tradingview_ta)
    r1 = ind_raw.get("Pivot.M.Classic.R1")
    s1 = ind_raw.get("Pivot.M.Classic.S1")

    indicators = {
        "rsi": {"value": rsi_v, "signal": _rsi_signal(rsi_v)},
        "atr": {"value": atr_v,
                "percent_of_price": (atr_v / close * 100) if atr_v else None,
                "volatility": "High" if (atr_v and close and atr_v/close*100 > 3)
                              else "Medium" if (atr_v and close and atr_v/close*100 > 1.5)
                              else "Low"},
        "ema": {"ema9": ema9, "ema20": ema20, "ema50": ema50, "ema200": ema200, "signals": []},
        "macd": {"macd_line": macd_line, "signal_line": macd_sig,
                 "histogram": (macd_line - macd_sig) if (macd_line and macd_sig) else None,
                 "crossover": macd_cross},
        "adx": {"value": adx_v,
                "trend_strength": "Strong Trend" if adx_v and adx_v >= 25
                                  else "Moderate" if adx_v and adx_v >= 20
                                  else "Weak/No Trend"},
        "bollinger_bands": {"upper": bb_up, "middle": sma20, "lower": bb_lo,
                            "width": bbw, "position": bb_pos},
        "support_resistance": {
            "nearest_support": s1,
            "nearest_resistance": r1,
        },
    }

    # Market structure verdict
    summary = getattr(analysis, "summary", {}) or {}
    reco = summary.get("RECOMMENDATION", "") or ""
    ms_trend = "Bullish" if "BUY" in reco else "Bearish" if "SELL" in reco else "Neutral"

    return TVSnapshot(
        symbol=symbol, exchange=exchange, timeframe=timeframe,
        price=close, open=open_p, high=high, low=low,
        volume=ind_raw.get("volume"),
        indicators=indicators,
        market_structure={"trend": ms_trend,
                          "trend_strength": indicators["adx"]["trend_strength"]},
        tf_context={"bias": ms_trend, "bias_reasons": [f"TV summary: {reco}"]},
        tv_recommendation={"overall_signal": reco or "NEUTRAL"},
        raw={"source": "tradingview_ta", "recommendation": reco},
    )


def _mtf_via_ta(symbol: str, exchange: str) -> "TVMultiTimeframe":
    """Multi-Timeframe-Alignment via tradingview_ta: pro Timeframe einzeln
    das Summary-Recommendation holen und in bullish/bearish/neutral mappen."""
    per_tf: dict[str, str] = {}
    trends: list[str] = []
    screener = _ta_screener_for(exchange)
    tfs = (("1W", "1W"), ("1D", "1D"), ("4h", "4h"), ("1h", "1h"), ("15m", "15m"))
    for label, tv_tf in tfs:
        iv = _TA_INTERVAL.get(tv_tf)
        if iv is None:
            continue
        try:
            handler = TA_Handler(symbol=symbol, exchange=exchange,
                                 screener=screener, interval=iv)
            analysis = handler.get_analysis()
            reco = ((getattr(analysis, "summary", {}) or {}).get("RECOMMENDATION") or "").upper()
            if "BUY" in reco: bias = "bullish"
            elif "SELL" in reco: bias = "bearish"
            else: bias = "neutral"
            per_tf[label] = bias
            trends.append(bias)
        except Exception:
            continue
    if not trends:
        return _mock_mtf(symbol)
    bull = sum(1 for b in trends if b == "bullish")
    bear = sum(1 for b in trends if b == "bearish")
    total = len(trends)
    if bull >= total - 1 and bull > bear:
        return TVMultiTimeframe(symbol=symbol, aligned=True, trend="bullish",
                                bias_per_tf=per_tf, raw={"source": "tradingview_ta"})
    if bear >= total - 1 and bear > bull:
        return TVMultiTimeframe(symbol=symbol, aligned=True, trend="bearish",
                                bias_per_tf=per_tf, raw={"source": "tradingview_ta"})
    return TVMultiTimeframe(symbol=symbol, aligned=False, trend="mixed",
                            bias_per_tf=per_tf, raw={"source": "tradingview_ta"})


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


_YAHOO_URL = (
    "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    "?interval=1m&range=1d&includePrePost=true"
)
_YAHOO_UA = "Mozilla/5.0 (compatible; TradingKI/1.0)"


def _fetch_yahoo_intraday(yahoo_symbol: str) -> list[list[float]]:
    """Fetch today's 1-minute close series from Yahoo. Returns [[ts_ms, price], ...]."""
    url = _YAHOO_URL.format(symbol=yahoo_symbol)
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": _YAHOO_UA})
            with urllib.request.urlopen(req, timeout=6) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            return _parse_yahoo_chart(payload)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as e:
            if attempt == 0:
                _time.sleep(0.6)
                continue
            logger.debug(f"yahoo intraday {yahoo_symbol} failed: {e!r}")
            return []
    return []


def _parse_yahoo_chart(payload: dict) -> list[list[float]]:
    try:
        result = payload["chart"]["result"][0]
        ts_list = result.get("timestamp") or []
        quote_block = result["indicators"]["quote"][0]
        closes = quote_block.get("close") or []
    except (KeyError, IndexError, TypeError):
        return []
    series: list[list[float]] = []
    for ts, close in zip(ts_list, closes):
        if close is None or ts is None:
            continue
        series.append([int(ts) * 1000, float(close)])
    return series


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
        "AUDUSD": 0.66, "USDCAD": 1.36, "USDCHF": 0.89,
        "NZDUSD": 0.60, "EURJPY": 170.0, "GBPJPY": 197.0,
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
