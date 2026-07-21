"""MetaTrader 5 data feed.

The MetaTrader5 Python package is Windows-only. This module is written so
that unit tests and the paper-trading loop can run on Linux/macOS too:
if the import fails, the class raises a clear error only when someone
actually tries to use it (lazy fail).

Usage:
    feed = MT5Feed(cfg)
    feed.connect()
    df = feed.bars("EURUSD", "M15", n=500)
    info = feed.symbol_info("EURUSD")
    feed.shutdown()
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pandas as pd
from loguru import logger

try:  # pragma: no cover - platform-specific
    import MetaTrader5 as mt5  # type: ignore
    _MT5_AVAILABLE = True
except Exception as e:  # ImportError or OSError on non-Windows
    mt5 = None  # type: ignore
    _MT5_AVAILABLE = False
    _MT5_IMPORT_ERROR = e


TF_MAP = {
    "M1": "TIMEFRAME_M1", "M5": "TIMEFRAME_M5", "M15": "TIMEFRAME_M15",
    "M30": "TIMEFRAME_M30", "H1": "TIMEFRAME_H1", "H4": "TIMEFRAME_H4",
    "D1": "TIMEFRAME_D1", "W1": "TIMEFRAME_W1",
}


@dataclass
class SymbolInfo:
    symbol: str
    bid: float
    ask: float
    spread_pips: float
    point: float             # smallest price increment
    digits: int
    contract_size: float
    volume_min: float
    volume_step: float
    volume_max: float


class MT5Feed:
    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self._connected = False

    # ---- lifecycle ---------------------------------------------------------
    def connect(self) -> None:
        if not _MT5_AVAILABLE:
            raise RuntimeError(
                "MetaTrader5 package not importable. It is Windows-only. "
                "Run this on a Windows machine with MT5 installed, or use "
                "trading_mode=paper with a mocked feed. "
                f"import error: {_MT5_IMPORT_ERROR!r}"
            )
        s = self.cfg.secrets
        init_kwargs: dict[str, Any] = {}
        if s.mt5_path:
            init_kwargs["path"] = s.mt5_path
        if s.mt5_login:
            init_kwargs["login"] = s.mt5_login
            init_kwargs["password"] = s.mt5_password
            init_kwargs["server"] = s.mt5_server

        ok = mt5.initialize(**init_kwargs)  # type: ignore[union-attr]
        if not ok:
            raise RuntimeError(f"mt5.initialize failed: {mt5.last_error()!r}")  # type: ignore[union-attr]

        term = mt5.terminal_info()  # type: ignore[union-attr]
        acc = mt5.account_info()  # type: ignore[union-attr]
        if not term or not acc:
            raise RuntimeError("MT5 connected but terminal/account info missing.")
        logger.info(
            f"MT5 connected. broker={acc.company} server={acc.server} "
            f"login={acc.login} balance={acc.balance} currency={acc.currency}"
        )
        for sym in self.cfg.symbols:
            if not mt5.symbol_select(sym, True):  # type: ignore[union-attr]
                logger.warning(f"Could not select symbol {sym} in Market Watch.")
        self._connected = True

    def shutdown(self) -> None:
        if _MT5_AVAILABLE and self._connected:
            mt5.shutdown()  # type: ignore[union-attr]
            self._connected = False

    # ---- data --------------------------------------------------------------
    def bars(self, symbol: str, timeframe: str, n: int = 500) -> pd.DataFrame:
        """Return the last ``n`` OHLC bars indexed by UTC datetime."""
        self._require_connected()
        tf_attr = TF_MAP.get(timeframe.upper())
        if not tf_attr:
            raise ValueError(f"unknown timeframe: {timeframe}")
        tf = getattr(mt5, tf_attr)  # type: ignore[union-attr]
        rates = mt5.copy_rates_from_pos(symbol, tf, 0, n)  # type: ignore[union-attr]
        if rates is None or len(rates) == 0:
            raise RuntimeError(
                f"no bars returned for {symbol} {timeframe}: "
                f"{mt5.last_error()!r}"  # type: ignore[union-attr]
            )
        df = pd.DataFrame(rates)
        df["time"] = pd.to_datetime(df["time"], unit="s", utc=True)
        df = df.rename(columns={"tick_volume": "volume"}).set_index("time")
        return df[["open", "high", "low", "close", "volume"]]

    def symbol_info(self, symbol: str) -> SymbolInfo:
        self._require_connected()
        tick = mt5.symbol_info_tick(symbol)  # type: ignore[union-attr]
        info = mt5.symbol_info(symbol)  # type: ignore[union-attr]
        if not tick or not info:
            raise RuntimeError(f"symbol_info failed for {symbol}")

        # spread in "pips" — for FX 1 pip = 10 * point (0.0001). For gold
        # people usually call 0.01 one pip. We use point-based fallback:
        pip_size = 10 * info.point if info.digits in (3, 5) else info.point
        spread_pips = (tick.ask - tick.bid) / pip_size if pip_size else 0.0

        return SymbolInfo(
            symbol=symbol,
            bid=tick.bid,
            ask=tick.ask,
            spread_pips=spread_pips,
            point=info.point,
            digits=info.digits,
            contract_size=info.trade_contract_size,
            volume_min=info.volume_min,
            volume_step=info.volume_step,
            volume_max=info.volume_max,
        )

    def server_time(self) -> datetime:
        self._require_connected()
        tick = mt5.symbol_info_tick(self.cfg.symbols[0])  # type: ignore[union-attr]
        if tick and tick.time:
            return datetime.fromtimestamp(tick.time, tz=timezone.utc)
        return datetime.now(tz=timezone.utc)

    # ---- helpers -----------------------------------------------------------
    def _require_connected(self) -> None:
        if not self._connected:
            raise RuntimeError("MT5Feed.connect() must be called first.")


class MockFeed:
    """Deterministic synthetic feed for tests and offline paper trading."""

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self._connected = False

    def connect(self) -> None:
        self._connected = True
        logger.warning("MockFeed active — using synthetic price data.")

    def shutdown(self) -> None:
        self._connected = False

    def bars(self, symbol: str, timeframe: str, n: int = 500) -> pd.DataFrame:
        import numpy as np
        rng = np.random.default_rng(hash((symbol, timeframe)) & 0xFFFFFFFF)
        # Random walk around a symbol-specific mid price
        base = {"EURUSD": 1.10, "GBPUSD": 1.27, "USDJPY": 155.0,
                "XAUUSD": 2350.0, "XAGUSD": 30.0}.get(symbol, 100.0)
        steps = rng.normal(0, base * 0.0005, size=n).cumsum()
        close = base + steps
        high = close + np.abs(rng.normal(0, base * 0.0003, size=n))
        low = close - np.abs(rng.normal(0, base * 0.0003, size=n))
        openp = np.concatenate([[close[0]], close[:-1]])
        idx = pd.date_range(end=pd.Timestamp.utcnow(), periods=n, freq="15min")
        return pd.DataFrame(
            {"open": openp, "high": high, "low": low, "close": close,
             "volume": rng.integers(100, 5000, size=n)},
            index=idx,
        )

    def symbol_info(self, symbol: str) -> SymbolInfo:
        mid = {"EURUSD": 1.10, "GBPUSD": 1.27, "USDJPY": 155.0,
               "XAUUSD": 2350.0, "XAGUSD": 30.0}.get(symbol, 100.0)
        digits = 3 if "JPY" in symbol else (2 if symbol in ("XAUUSD", "XAGUSD") else 5)
        point = 10 ** -digits
        return SymbolInfo(
            symbol=symbol, bid=mid, ask=mid + point * 10,
            spread_pips=1.0, point=point, digits=digits,
            contract_size=100000 if "JPY" in symbol or symbol[:3] in ("EUR", "GBP", "USD") else 100,
            volume_min=0.01, volume_step=0.01, volume_max=100.0,
        )

    def server_time(self) -> datetime:
        return datetime.now(tz=timezone.utc)


def build_feed(cfg):
    """Return a real MT5Feed if MT5 is importable, else a MockFeed."""
    if _MT5_AVAILABLE and cfg.trading_mode in ("demo", "live"):
        return MT5Feed(cfg)
    logger.info(
        "Using MockFeed (paper mode or MT5 not available on this platform)."
    )
    return MockFeed(cfg)
