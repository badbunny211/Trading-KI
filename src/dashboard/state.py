"""In-memory dashboard state — shared between the engine and the HTTP server."""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


@dataclass
class SymbolCard:
    symbol: str
    price: float | None = None
    regime: str = "unknown"
    direction: str = ""
    confidence: float = 0.0
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    rr: float | None = None
    tf_bias: dict[str, str] = field(default_factory=dict)
    macro_note: str = ""
    warnings: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    reversal_direction: str = ""      # "" | "bullish" | "bearish"
    reversal_confidence: float = 0.0
    reversal_patterns: list[str] = field(default_factory=list)
    updated_at: str = ""


@dataclass
class Snapshot:
    started_at: str
    equity: float = 10_000.0
    day_pnl: float = 0.0
    week_pnl: float = 0.0
    open_positions: int = 0
    trades_today: int = 0
    kill_switch_engaged: bool = False
    kill_reason: str = ""
    auto_trading_on: bool = False
    trading_mode: str = "paper"
    live_execution_confirmed: bool = False
    symbols: dict[str, SymbolCard] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    signals: list[dict[str, Any]] = field(default_factory=list)


class DashboardState:
    """Thread-safe container that the engine writes to and the HTTP server reads."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._snap = Snapshot(started_at=_now())
        self._events: deque[dict[str, Any]] = deque(maxlen=200)
        self._signals: deque[dict[str, Any]] = deque(maxlen=100)
        self._auto_trading_on = False
        self._kill_release_requested = False
        self._emergency_stop = False

    # ---- writer side (engine) ---------------------------------------------
    def set_meta(self, *, trading_mode: str, live_execution_confirmed: bool) -> None:
        with self._lock:
            self._snap.trading_mode = trading_mode
            self._snap.live_execution_confirmed = live_execution_confirmed

    def update_account(self, *, equity: float, day_pnl: float, week_pnl: float,
                       open_positions: int, trades_today: int,
                       kill_switch_engaged: bool, kill_reason: str) -> None:
        with self._lock:
            self._snap.equity = equity
            self._snap.day_pnl = day_pnl
            self._snap.week_pnl = week_pnl
            self._snap.open_positions = open_positions
            self._snap.trades_today = trades_today
            self._snap.kill_switch_engaged = kill_switch_engaged
            self._snap.kill_reason = kill_reason
            self._snap.auto_trading_on = self._auto_trading_on

    def upsert_symbol(self, card: SymbolCard) -> None:
        with self._lock:
            card.updated_at = _now()
            self._snap.symbols[card.symbol] = card

    def log_event(self, kind: str, message: str) -> None:
        with self._lock:
            self._events.append({"time": _now(), "kind": kind, "message": message})

    def log_signal(self, sig: dict[str, Any]) -> None:
        with self._lock:
            sig = dict(sig)
            sig.setdefault("time", _now())
            self._signals.append(sig)

    # ---- reader side (HTTP) -----------------------------------------------
    def json(self) -> dict[str, Any]:
        with self._lock:
            return {
                "started_at": self._snap.started_at,
                "now": _now(),
                "equity": self._snap.equity,
                "day_pnl": self._snap.day_pnl,
                "week_pnl": self._snap.week_pnl,
                "open_positions": self._snap.open_positions,
                "trades_today": self._snap.trades_today,
                "kill_switch_engaged": self._snap.kill_switch_engaged,
                "kill_reason": self._snap.kill_reason,
                "auto_trading_on": self._auto_trading_on,
                "trading_mode": self._snap.trading_mode,
                "live_execution_confirmed": self._snap.live_execution_confirmed,
                "symbols": {k: v.__dict__ for k, v in self._snap.symbols.items()},
                "events": list(self._events),
                "signals": list(self._signals),
            }

    # ---- control-plane ----------------------------------------------------
    def set_auto_trading(self, on: bool) -> bool:
        with self._lock:
            self._auto_trading_on = bool(on)
            return self._auto_trading_on

    @property
    def auto_trading_on(self) -> bool:
        with self._lock:
            return self._auto_trading_on

    def request_kill_release(self) -> None:
        with self._lock:
            self._kill_release_requested = True

    def consume_kill_release(self) -> bool:
        with self._lock:
            v = self._kill_release_requested
            self._kill_release_requested = False
            return v

    def emergency_stop(self) -> None:
        with self._lock:
            self._emergency_stop = True
            self._auto_trading_on = False

    @property
    def emergency_stopped(self) -> bool:
        with self._lock:
            return self._emergency_stop


def _now() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
