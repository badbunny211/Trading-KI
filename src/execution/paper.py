"""In-memory paper trader.

Simulates fills at the signal's entry price with the given SL/TP. On each
tick (call to ``mark_to_market``) we check whether SL or TP has been hit
in the latest bar's high/low range and, if so, close the position at that
level. Simple, honest, no slippage modeling — good enough for validating
the strategy's directional edge.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import pandas as pd
from loguru import logger

from ..analysis.signal import Signal
from ..data.mt5_feed import SymbolInfo


@dataclass
class Position:
    id: int
    time_opened: datetime
    symbol: str
    direction: str          # long/short
    entry: float
    stop_loss: float
    take_profit: float
    lots: float
    pip_value: float        # in account currency per pip per lot
    time_closed: datetime | None = None
    close_price: float | None = None
    realized_pnl: float = 0.0
    close_reason: str = ""


@dataclass
class PaperBroker:
    starting_equity: float
    journal_path: Path
    positions: dict[int, Position] = field(default_factory=dict)
    closed: list[Position] = field(default_factory=list)
    equity: float = 0.0
    _seq: int = 0

    def __post_init__(self) -> None:
        self.equity = self.starting_equity
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)

    # ---- lifecycle -----------------------------------------------------
    def account_equity(self) -> float:
        return self.equity + sum(self._unrealized(p) for p in self.positions.values())

    def account_currency(self) -> str:
        return "USD"

    def open_positions_count(self) -> int:
        return len(self.positions)

    # ---- orders --------------------------------------------------------
    def open(self, signal: Signal, lots: float, info: SymbolInfo) -> Position | None:
        if lots <= 0:
            logger.info(f"paper: skipping open, lots=0 for {signal.symbol}")
            return None
        self._seq += 1
        pip_size = 10 * info.point if info.digits in (3, 5) else info.point
        pip_value_per_lot = pip_size * info.contract_size  # approx, USD account
        pos = Position(
            id=self._seq,
            time_opened=datetime.now(timezone.utc),
            symbol=signal.symbol,
            direction=signal.direction,
            entry=signal.entry,
            stop_loss=signal.stop_loss,
            take_profit=signal.take_profit,
            lots=lots,
            pip_value=pip_value_per_lot,
        )
        self.positions[pos.id] = pos
        logger.info(f"paper: OPEN #{pos.id} {pos.symbol} {pos.direction} {lots}lot "
                    f"@ {pos.entry:.5f} SL={pos.stop_loss:.5f} TP={pos.take_profit:.5f}")
        self._journal({"event": "open", **_pos_to_dict(pos)})
        return pos

    def mark_to_market(self, symbol: str, bar: pd.Series) -> Iterable[Position]:
        """Close positions whose SL or TP fell within [bar.low, bar.high].

        Returns the positions that were closed this call.
        """
        closed_now: list[Position] = []
        for pid, p in list(self.positions.items()):
            if p.symbol != symbol:
                continue
            hi, lo = float(bar["high"]), float(bar["low"])
            close_price: float | None = None
            reason = ""
            if p.direction == "long":
                if lo <= p.stop_loss:
                    close_price, reason = p.stop_loss, "SL"
                elif hi >= p.take_profit:
                    close_price, reason = p.take_profit, "TP"
            else:
                if hi >= p.stop_loss:
                    close_price, reason = p.stop_loss, "SL"
                elif lo <= p.take_profit:
                    close_price, reason = p.take_profit, "TP"
            if close_price is not None:
                self._close(p, close_price, reason)
                closed_now.append(p)
        return closed_now

    def _close(self, p: Position, price: float, reason: str) -> None:
        p.time_closed = datetime.now(timezone.utc)
        p.close_price = price
        p.close_reason = reason
        pnl_price = (price - p.entry) if p.direction == "long" else (p.entry - price)
        pip_size = _pip_size_from_entry(p.entry, p.symbol)
        pips = pnl_price / pip_size if pip_size else 0
        p.realized_pnl = pips * p.pip_value * p.lots
        self.equity += p.realized_pnl
        self.closed.append(p)
        del self.positions[p.id]
        logger.info(f"paper: CLOSE #{p.id} {p.symbol} {reason} @ {price:.5f} "
                    f"PnL={p.realized_pnl:+.2f}")
        self._journal({"event": "close", "reason": reason, **_pos_to_dict(p)})

    def _unrealized(self, p: Position) -> float:
        # We don't track ticks in paper mode; approximate 0 between bars.
        return 0.0

    def _journal(self, row: dict) -> None:
        with self.journal_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, default=str) + "\n")


def _pip_size_from_entry(entry: float, symbol: str) -> float:
    sym = symbol.upper()
    if "JPY" in sym:
        return 0.01
    if sym in ("XAUUSD",):
        return 0.1
    if sym in ("XAGUSD",):
        return 0.01
    return 0.0001


def _pos_to_dict(p: Position) -> dict:
    d = asdict(p)
    d["time_opened"] = p.time_opened.isoformat()
    if p.time_closed:
        d["time_closed"] = p.time_closed.isoformat()
    return d
