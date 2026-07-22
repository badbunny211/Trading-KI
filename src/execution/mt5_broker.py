"""Real MT5 broker — production-hardened.

Sends live market orders with SL/TP attached. Owns its own
``mt5.initialize()`` (idempotent) so it works regardless of what data source
the engine uses. Live orders are journaled to ``logs/trades.jsonl``,
mirroring the paper broker.

Hardening:

- ``filling_mode`` derived from ``mt5.symbol_info(symbol).filling_mode``
  bitmask (IOC=1, FOK=2, RETURN=4); on ``TRADE_RETCODE_INVALID_FILL`` the
  broker retries once with the next supported option.
- ``entry``, ``sl`` and ``tp`` rounded to ``info.digits`` before sending.
- SL/TP clamped to ``symbol_info.trade_stops_level`` so brokers don't
  reject "too close to market".
- Live fills append ``{"event": "open"|"close", "live": true, ...}`` to
  the journal.

Docs: https://www.mql5.com/en/docs/python_metatrader5/mt5ordersend_py
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from loguru import logger

try:  # pragma: no cover — Windows-only package
    import MetaTrader5 as mt5  # type: ignore
    _MT5_AVAILABLE = True
except Exception:
    mt5 = None  # type: ignore
    _MT5_AVAILABLE = False

from ..analysis.signal import Signal


@dataclass
class OrderResult:
    ok: bool
    order_id: int | None
    price: float | None
    retcode: int | None
    comment: str


# Filling-mode bitmask constants — TradingView / MT5 docs.
_FILL_IOC = 1
_FILL_FOK = 2
_FILL_RETURN = 4


class MT5Broker:
    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self._connected = False
        journal_rel = cfg.logging_cfg.get("trade_journal", "logs/trades.jsonl")
        self._journal_path: Path = cfg.root / journal_rel
        self._journal_path.parent.mkdir(parents=True, exist_ok=True)
        if not _MT5_AVAILABLE:
            raise RuntimeError(
                "MetaTrader5 package not importable — cannot run MT5Broker. "
                "MT5 is Windows-only. Set data.source to 'tradingview_mcp' "
                "or trading_mode to 'paper' on Linux/macOS."
            )

    # ---- connection ----------------------------------------------------
    def connect(self) -> None:
        """Idempotent ``mt5.initialize`` from ``cfg.secrets``.

        Safe to call multiple times: MT5 handles re-init as a no-op.
        Raises with a clear message if credentials are missing.
        """
        if self._connected:
            return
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

        acc = mt5.account_info()  # type: ignore[union-attr]
        term = mt5.terminal_info()  # type: ignore[union-attr]
        if not acc or not term:
            raise RuntimeError("MT5 connected but account/terminal info missing.")
        logger.info(
            f"MT5 connected. broker={acc.company} server={acc.server} "
            f"login={acc.login} balance={acc.balance} currency={acc.currency}"
        )
        for sym in self.cfg.symbols:
            if not mt5.symbol_select(sym, True):  # type: ignore[union-attr]
                logger.warning(f"could not select symbol {sym} in Market Watch")
        self._connected = True

    def shutdown(self) -> None:
        if self._connected:
            try:
                mt5.shutdown()  # type: ignore[union-attr]
            except Exception:
                pass
            self._connected = False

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
    def open(self, signal: Signal, lots: float, info) -> OrderResult | None:
        if lots <= 0:
            return None
        self.connect()

        sym_info = mt5.symbol_info(signal.symbol)  # type: ignore[union-attr]
        if sym_info is None:
            logger.error(f"symbol_info({signal.symbol}) returned None — cannot open")
            return OrderResult(False, None, None, None, "symbol_info missing")

        digits = int(getattr(sym_info, "digits", info.digits))
        point = float(getattr(sym_info, "point", info.point))
        stops_level = int(getattr(sym_info, "trade_stops_level", 0) or 0)

        order_type = mt5.ORDER_TYPE_BUY if signal.direction == "long" else mt5.ORDER_TYPE_SELL  # type: ignore[union-attr]
        tick = mt5.symbol_info_tick(signal.symbol)  # type: ignore[union-attr]
        price = tick.ask if signal.direction == "long" else tick.bid

        entry_rounded = round(float(price), digits)
        sl, tp = _clamp_stops(
            direction=signal.direction,
            price=entry_rounded,
            sl=float(signal.stop_loss),
            tp=float(signal.take_profit),
            point=point,
            stops_level=stops_level,
            digits=digits,
        )

        filling_order = _pick_filling_options(sym_info)
        last_result = None
        for i, filling in enumerate(filling_order):
            request = {
                "action":       mt5.TRADE_ACTION_DEAL,          # type: ignore[union-attr]
                "symbol":       signal.symbol,
                "volume":       float(lots),
                "type":         order_type,
                "price":        entry_rounded,
                "sl":           sl,
                "tp":           tp,
                "deviation":    20,
                "magic":        20260721,
                "comment":      "trading-ki",
                "type_time":    mt5.ORDER_TIME_GTC,             # type: ignore[union-attr]
                "type_filling": filling,
            }
            result = mt5.order_send(request)                    # type: ignore[union-attr]
            if result is None:
                err = mt5.last_error()                          # type: ignore[union-attr]
                logger.error(f"mt5 order_send returned None: {err!r}")
                return OrderResult(False, None, None, None, f"send failed: {err}")

            invalid_fill = getattr(mt5, "TRADE_RETCODE_INVALID_FILL", 10030)  # type: ignore[union-attr]
            if result.retcode == invalid_fill and i < len(filling_order) - 1:
                logger.warning(
                    f"MT5 rejected filling={filling}, retrying with next option"
                )
                last_result = result
                continue

            ok = result.retcode == mt5.TRADE_RETCODE_DONE       # type: ignore[union-attr]
            logger.info(
                f"MT5 {'OPEN' if ok else 'REJECT'} {signal.symbol} {signal.direction} "
                f"{lots}lot @ {result.price} retcode={result.retcode} ({result.comment})"
            )
            if ok:
                self._journal({
                    "event": "open", "live": True,
                    "symbol": signal.symbol, "direction": signal.direction,
                    "volume": float(lots), "price": float(result.price),
                    "sl": sl, "tp": tp, "order_id": int(result.order),
                    "retcode": int(result.retcode), "filling": int(filling),
                    "time": _iso_now(),
                })
            return OrderResult(
                ok=ok, order_id=result.order if ok else None,
                price=result.price, retcode=result.retcode,
                comment=result.comment,
            )
        return OrderResult(
            ok=False, order_id=None, price=None,
            retcode=getattr(last_result, "retcode", None) if last_result else None,
            comment="all filling modes rejected",
        )

    def close_all(self, symbol: str | None = None) -> None:
        self.connect()
        positions = mt5.positions_get(symbol=symbol) if symbol else mt5.positions_get()  # type: ignore[union-attr]
        if not positions:
            return
        for p in positions:
            self._close_position(p)

    def _close_position(self, p) -> None:
        opp_type = mt5.ORDER_TYPE_SELL if p.type == mt5.ORDER_TYPE_BUY else mt5.ORDER_TYPE_BUY  # type: ignore[union-attr]
        sym_info = mt5.symbol_info(p.symbol)  # type: ignore[union-attr]
        tick = mt5.symbol_info_tick(p.symbol)  # type: ignore[union-attr]
        price = tick.bid if opp_type == mt5.ORDER_TYPE_SELL else tick.ask  # type: ignore[union-attr]
        digits = int(getattr(sym_info, "digits", 5)) if sym_info else 5
        filling_order = _pick_filling_options(sym_info) if sym_info else [mt5.ORDER_FILLING_IOC]  # type: ignore[union-attr]

        for i, filling in enumerate(filling_order):
            request = {
                "action":   mt5.TRADE_ACTION_DEAL,        # type: ignore[union-attr]
                "symbol":   p.symbol,
                "volume":   float(p.volume),
                "type":     opp_type,
                "position": int(p.ticket),
                "price":    round(float(price), digits),
                "deviation": 20,
                "magic":    20260721,
                "comment":  "trading-ki close",
                "type_time": mt5.ORDER_TIME_GTC,          # type: ignore[union-attr]
                "type_filling": filling,
            }
            result = mt5.order_send(request)              # type: ignore[union-attr]
            invalid_fill = getattr(mt5, "TRADE_RETCODE_INVALID_FILL", 10030)  # type: ignore[union-attr]
            if result is not None and result.retcode == invalid_fill and i < len(filling_order) - 1:
                continue
            ok = result is not None and result.retcode == mt5.TRADE_RETCODE_DONE  # type: ignore[union-attr]
            logger.info(f"MT5 CLOSE {p.symbol} ticket={p.ticket} ok={ok}")
            if ok:
                self._journal({
                    "event": "close", "live": True,
                    "symbol": p.symbol, "ticket": int(p.ticket),
                    "volume": float(p.volume), "price": float(result.price),
                    "retcode": int(result.retcode), "filling": int(filling),
                    "time": _iso_now(),
                })
            return

    # ---- journaling ----------------------------------------------------
    def _journal(self, row: dict[str, Any]) -> None:
        try:
            with self._journal_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
        except Exception as e:  # pragma: no cover
            logger.warning(f"live-journal write failed: {e!r}")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _pick_filling_options(sym_info) -> list[int]:
    """Return an ordered filling-mode preference list from the bitmask.

    Prefers IOC first (works on most brokers), then FOK, then RETURN.
    Anything not in the broker's ``filling_mode`` bitmask is dropped.
    """
    mask = int(getattr(sym_info, "filling_mode", 0) or 0)
    order: list[int] = []
    if not mask:  # broker did not report — try IOC first
        return [
            getattr(mt5, "ORDER_FILLING_IOC", 1),      # type: ignore[union-attr]
            getattr(mt5, "ORDER_FILLING_FOK", 0),      # type: ignore[union-attr]
            getattr(mt5, "ORDER_FILLING_RETURN", 2),   # type: ignore[union-attr]
        ]
    for bit, const_name in (
        (_FILL_IOC, "ORDER_FILLING_IOC"),
        (_FILL_FOK, "ORDER_FILLING_FOK"),
        (_FILL_RETURN, "ORDER_FILLING_RETURN"),
    ):
        if mask & bit:
            order.append(getattr(mt5, const_name))     # type: ignore[union-attr]
    if not order:  # unknown mask — fallback
        order.append(getattr(mt5, "ORDER_FILLING_IOC", 1))  # type: ignore[union-attr]
    return order


def _clamp_stops(
    direction: str,
    price: float,
    sl: float,
    tp: float,
    point: float,
    stops_level: int,
    digits: int,
) -> tuple[float, float]:
    """Enforce ``stops_level`` distance between price and SL/TP.

    If SL or TP is closer than ``stops_level * point`` to the entry price,
    push it just past that threshold in the correct direction. Returns
    the (possibly adjusted) ``(sl, tp)`` rounded to ``digits``.
    """
    if stops_level <= 0 or point <= 0:
        return round(sl, digits), round(tp, digits)
    min_dist = (stops_level + 1) * point   # +1 to be safely outside
    if direction == "long":
        if price - sl < min_dist:
            sl = price - min_dist
            logger.warning(f"stops_level clamped: SL pushed to {sl}")
        if tp - price < min_dist:
            tp = price + min_dist
            logger.warning(f"stops_level clamped: TP pushed to {tp}")
    else:  # short
        if sl - price < min_dist:
            sl = price + min_dist
            logger.warning(f"stops_level clamped: SL pushed to {sl}")
        if price - tp < min_dist:
            tp = price - min_dist
            logger.warning(f"stops_level clamped: TP pushed to {tp}")
    return round(sl, digits), round(tp, digits)


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()
