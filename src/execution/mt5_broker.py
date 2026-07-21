"""Real MT5 broker.

Sends actual market orders with SL/TP attached. The two-key launch check
(`effective_live`) must be true; otherwise every call is a no-op that
routes to the paper broker path from the outside.

Documentation:  https://www.mql5.com/en/docs/python_metatrader5/mt5ordersend_py
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from loguru import logger

try:  # pragma: no cover
    import MetaTrader5 as mt5  # type: ignore
    _MT5_AVAILABLE = True
except Exception:
    mt5 = None  # type: ignore
    _MT5_AVAILABLE = False

from ..analysis.signal import Signal
from ..data.mt5_feed import SymbolInfo


@dataclass
class OrderResult:
    ok: bool
    order_id: int | None
    price: float | None
    retcode: int | None
    comment: str


class MT5Broker:
    def __init__(self, cfg) -> None:
        self.cfg = cfg
        if not _MT5_AVAILABLE:
            raise RuntimeError("MetaTrader5 package not importable — cannot run MT5Broker.")

    # ---- account -------------------------------------------------------
    def account_equity(self) -> float:
        acc = mt5.account_info()  # type: ignore[union-attr]
        return float(acc.equity) if acc else 0.0

    def account_currency(self) -> str:
        acc = mt5.account_info()  # type: ignore[union-attr]
        return acc.currency if acc else "USD"

    def open_positions_count(self) -> int:
        pos = mt5.positions_get()  # type: ignore[union-attr]
        return len(pos) if pos else 0

    def positions_for(self, symbol: str) -> list:
        pos = mt5.positions_get(symbol=symbol)  # type: ignore[union-attr]
        return list(pos) if pos else []

    # ---- orders --------------------------------------------------------
    def open(self, signal: Signal, lots: float, info: SymbolInfo) -> OrderResult | None:
        if lots <= 0:
            return None
        order_type = mt5.ORDER_TYPE_BUY if signal.direction == "long" else mt5.ORDER_TYPE_SELL  # type: ignore[union-attr]
        tick = mt5.symbol_info_tick(signal.symbol)  # type: ignore[union-attr]
        price = tick.ask if signal.direction == "long" else tick.bid

        request = {
            "action":       mt5.TRADE_ACTION_DEAL,          # type: ignore[union-attr]
            "symbol":       signal.symbol,
            "volume":       lots,
            "type":         order_type,
            "price":        price,
            "sl":           signal.stop_loss,
            "tp":           signal.take_profit,
            "deviation":    20,
            "magic":        20260721,
            "comment":      "trading-ki",
            "type_time":    mt5.ORDER_TIME_GTC,             # type: ignore[union-attr]
            "type_filling": mt5.ORDER_FILLING_IOC,          # type: ignore[union-attr]
        }
        result = mt5.order_send(request)                    # type: ignore[union-attr]
        if result is None:
            err = mt5.last_error()                          # type: ignore[union-attr]
            logger.error(f"mt5 order_send returned None: {err!r}")
            return OrderResult(False, None, None, None, f"send failed: {err}")

        ok = result.retcode == mt5.TRADE_RETCODE_DONE       # type: ignore[union-attr]
        logger.info(
            f"MT5 {'OPEN' if ok else 'REJECT'} {signal.symbol} {signal.direction} "
            f"{lots}lot @ {result.price} retcode={result.retcode} ({result.comment})"
        )
        return OrderResult(
            ok=ok,
            order_id=result.order if ok else None,
            price=result.price,
            retcode=result.retcode,
            comment=result.comment,
        )

    def close_all(self, symbol: str | None = None) -> None:
        positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()  # type: ignore[union-attr]
        if not positions:
            return
        for p in positions:
            self._close_position(p)

    def _close_position(self, p) -> None:
        opp_type = mt5.ORDER_TYPE_SELL if p.type == mt5.ORDER_TYPE_BUY else mt5.ORDER_TYPE_BUY  # type: ignore[union-attr]
        tick = mt5.symbol_info_tick(p.symbol)  # type: ignore[union-attr]
        price = tick.bid if opp_type == mt5.ORDER_TYPE_SELL else tick.ask  # type: ignore[union-attr]
        request = {
            "action":   mt5.TRADE_ACTION_DEAL,        # type: ignore[union-attr]
            "symbol":   p.symbol,
            "volume":   p.volume,
            "type":     opp_type,
            "position": p.ticket,
            "price":    price,
            "deviation": 20,
            "magic":    20260721,
            "comment":  "trading-ki close",
            "type_time": mt5.ORDER_TIME_GTC,          # type: ignore[union-attr]
            "type_filling": mt5.ORDER_FILLING_IOC,    # type: ignore[union-attr]
        }
        result = mt5.order_send(request)              # type: ignore[union-attr]
        ok = result is not None and result.retcode == mt5.TRADE_RETCODE_DONE  # type: ignore[union-attr]
        logger.info(f"MT5 CLOSE {p.symbol} ticket={p.ticket} ok={ok}")
