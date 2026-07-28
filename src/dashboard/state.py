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
    updated_at: str = ""
    intraday: list[list[float]] = field(default_factory=list)
    day_change_pct: float | None = None
    # New — ranker output for the "Today's Focus" panel.
    grade: str = ""              # "A" | "B" | "C" | "D" | ""
    grade_score: float = 0.0     # 0..1
    grade_reasons: list[str] = field(default_factory=list)
    # New — Live-Reversal-Detector output
    reversal_direction: str = ""     # expect_up / expect_down / continue_up / ... / wait
    reversal_score: float = 0.0
    reversal_note: str = ""
    suggested_order: dict = field(default_factory=dict)


@dataclass
class BrokerStatus:
    kind: str = "paper"          # "paper" | "mt5"
    connected: bool = False
    broker: str = ""             # e.g. "IC Markets"
    server: str = ""             # e.g. "ICMarkets-Demo02"
    login: int | None = None
    balance: float | None = None
    currency: str = "USD"
    last_error: str = ""
    last_ping_at: str = ""


@dataclass
class NotifierStatus:
    channel: str = "pushover"
    configured: bool = False
    sends_ok: int = 0
    sends_failed: int = 0
    last_send_at: str = ""
    last_send_kind: str = ""
    last_send_title: str = ""
    last_error: str = ""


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
    top_pick: dict[str, Any] | None = None
    ranked: list[dict[str, Any]] = field(default_factory=list)
    broker: BrokerStatus = field(default_factory=BrokerStatus)
    notifier: NotifierStatus = field(default_factory=NotifierStatus)
    session_open: bool = True
    session_name: str = "London"
    session_reason: str = ""
    # Data source: "tradingview_mcp" | "tradingview_ta" | "mock"
    data_source: str = "mock"
    data_source_live: bool = False
    data_last_fetch_ok: bool = False
    # Nutzer-Eingabe: sein wirkliches Gesamtkapital in USD
    user_capital: float | None = None       # None = nutze Broker-Equity
    max_risk_pct: float = 1.0               # Ziel: 1 % pro Trade (Cap 2 %)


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
        self._test_push_requested = False
        self._mt5_ping_requested = False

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

    def set_ranking(self, summary: dict[str, Any]) -> None:
        with self._lock:
            self._snap.top_pick = summary.get("top_pick")
            self._snap.ranked = list(summary.get("ranked") or [])
            # Copy grade back into each symbol card if present
            for r in self._snap.ranked:
                sym = r.get("symbol")
                card = self._snap.symbols.get(sym)
                if card:
                    card.grade = r.get("grade", "")
                    card.grade_score = float(r.get("score", 0.0))
                    card.grade_reasons = list(r.get("reasons") or [])

    def set_broker(self, status: BrokerStatus) -> None:
        with self._lock:
            self._snap.broker = status

    def update_notifier(self, *, configured: bool | None = None,
                        sends_ok: int | None = None, sends_failed: int | None = None,
                        last_send_kind: str | None = None,
                        last_send_title: str | None = None,
                        last_error: str | None = None) -> None:
        with self._lock:
            n = self._snap.notifier
            if configured is not None: n.configured = configured
            if sends_ok is not None: n.sends_ok = sends_ok
            if sends_failed is not None: n.sends_failed = sends_failed
            if last_send_kind is not None:
                n.last_send_kind = last_send_kind
                n.last_send_at = _now()
            if last_send_title is not None: n.last_send_title = last_send_title
            if last_error is not None: n.last_error = last_error

    def note_notifier_send(self, kind: str, title: str, ok: bool, error: str = "") -> None:
        with self._lock:
            n = self._snap.notifier
            if ok:
                n.sends_ok += 1
                n.last_error = ""
            else:
                n.sends_failed += 1
                if error:
                    n.last_error = error
            n.last_send_kind = kind
            n.last_send_title = title
            n.last_send_at = _now()

    def set_session(self, *, open_: bool, name: str, reason: str = "") -> None:
        with self._lock:
            self._snap.session_open = open_
            self._snap.session_name = name
            self._snap.session_reason = reason

    def set_data_source(self, source: str, fetch_ok: bool) -> None:
        with self._lock:
            self._snap.data_source = source
            self._snap.data_source_live = source in ("tradingview_mcp", "tradingview_ta")
            self._snap.data_last_fetch_ok = bool(fetch_ok)

    def set_user_capital(self, amount: float | None, risk_pct: float | None = None) -> None:
        with self._lock:
            if amount is not None:
                self._snap.user_capital = max(0.0, float(amount)) or None
            if risk_pct is not None:
                self._snap.max_risk_pct = max(0.1, min(2.0, float(risk_pct)))

    @property
    def user_capital(self) -> float | None:
        with self._lock:
            return self._snap.user_capital

    @property
    def user_risk_pct(self) -> float:
        with self._lock:
            return self._snap.max_risk_pct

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
                "top_pick": self._snap.top_pick,
                "ranked": self._snap.ranked,
                "broker": self._snap.broker.__dict__,
                "notifier": self._snap.notifier.__dict__,
                "session": {
                    "open": self._snap.session_open,
                    "name": self._snap.session_name,
                    "reason": self._snap.session_reason,
                },
                "data_source": {
                    "name": self._snap.data_source,
                    "live": self._snap.data_source_live,
                    "last_fetch_ok": self._snap.data_last_fetch_ok,
                },
                "user_capital": self._snap.user_capital,
                "max_risk_pct": self._snap.max_risk_pct,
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

    def request_test_push(self) -> None:
        with self._lock:
            self._test_push_requested = True

    def consume_test_push(self) -> bool:
        with self._lock:
            v = self._test_push_requested
            self._test_push_requested = False
            return v

    def request_mt5_ping(self) -> None:
        with self._lock:
            self._mt5_ping_requested = True

    def consume_mt5_ping(self) -> bool:
        with self._lock:
            v = self._mt5_ping_requested
            self._mt5_ping_requested = False
            return v


def _now() -> str:
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
