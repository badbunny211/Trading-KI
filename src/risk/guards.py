"""Risk guardrails and kill-switches.

Every guard here is HARD: if it says no, no order goes out. There is no
override flag in code — you would have to edit config.yaml, which is
intentional.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone

from loguru import logger


@dataclass
class GuardResult:
    ok: bool
    reason: str = ""


@dataclass
class RiskState:
    day: date
    day_start_equity: float
    week_start_equity: float
    day_realized_pnl: float = 0.0
    week_realized_pnl: float = 0.0
    open_positions: int = 0
    trades_today: int = 0
    kill_switch_engaged: bool = False
    kill_reason: str = ""
    triggered_reasons: list[str] = field(default_factory=list)


def new_state(equity: float, now: datetime | None = None) -> RiskState:
    now = now or datetime.now(timezone.utc)
    return RiskState(
        day=now.date(),
        day_start_equity=equity,
        week_start_equity=equity,
    )


def roll_over(state: RiskState, equity: float, now: datetime | None = None) -> RiskState:
    """Reset daily buckets at the start of a new UTC day; weekly on Monday."""
    now = now or datetime.now(timezone.utc)
    today = now.date()
    if today != state.day:
        state.day = today
        state.day_start_equity = equity
        state.day_realized_pnl = 0.0
        state.trades_today = 0
        # Weekly roll on Monday
        if now.weekday() == 0:
            state.week_start_equity = equity
            state.week_realized_pnl = 0.0
        state.kill_switch_engaged = False
        state.kill_reason = ""
        state.triggered_reasons.clear()
        logger.info(f"risk state rolled over for {today}")
    return state


# ---- individual guards --------------------------------------------------
def check_daily_loss(state: RiskState, cfg) -> GuardResult:
    limit_pct = cfg.risk["max_daily_loss_pct"]
    if state.day_start_equity <= 0:
        return GuardResult(True)
    loss_pct = -state.day_realized_pnl / state.day_start_equity * 100.0
    if loss_pct >= limit_pct:
        return GuardResult(False, f"daily loss {loss_pct:.2f}% >= {limit_pct}%")
    return GuardResult(True)


def check_weekly_loss(state: RiskState, cfg) -> GuardResult:
    limit_pct = cfg.risk["max_weekly_loss_pct"]
    if state.week_start_equity <= 0:
        return GuardResult(True)
    loss_pct = -state.week_realized_pnl / state.week_start_equity * 100.0
    if loss_pct >= limit_pct:
        return GuardResult(False, f"weekly loss {loss_pct:.2f}% >= {limit_pct}%")
    return GuardResult(True)


def check_max_positions(state: RiskState, cfg) -> GuardResult:
    cap = int(cfg.risk["max_concurrent_positions"])
    if state.open_positions >= cap:
        return GuardResult(False, f"{state.open_positions} open positions >= cap {cap}")
    return GuardResult(True)


def check_spread(symbol: str, spread_pips: float, cfg, spread_pct: float | None = None) -> GuardResult:
    """Spread guard — checks both the legacy pips cap and the % cap.

    ``spread_pct`` is the current spread as a percentage of price (0..100).
    Only enforced when ``max_spread_pct`` is present in config.
    """
    caps_pips = cfg.risk.get("max_spread_pips", {}) or {}
    cap_pips = caps_pips.get(symbol)
    if cap_pips is not None and spread_pips > cap_pips:
        return GuardResult(False, f"spread {spread_pips:.1f}p > cap {cap_pips}p for {symbol}")

    caps_pct = cfg.risk.get("max_spread_pct", {}) or {}
    if spread_pct is not None:
        cap_pct = caps_pct.get(symbol, caps_pct.get("default"))
        if cap_pct is not None and spread_pct > float(cap_pct):
            return GuardResult(
                False,
                f"spread {spread_pct:.3f}% > cap {cap_pct}% for {symbol}",
            )
    return GuardResult(True)


def check_sl_size(symbol: str, entry: float, sl: float, cfg) -> GuardResult:
    """Hard cap on how far SL may sit from entry, in pips.

    Mirrors ``risk.max_sl_pips`` in config. Fails closed — better to skip
    a trade than to eat a 100-pip loss from a wild ATR spike.
    """
    caps = cfg.risk.get("max_sl_pips") or {}
    cap_pips = caps.get(symbol, caps.get("default"))
    if cap_pips is None:
        return GuardResult(True)
    sym = symbol.upper()
    if "JPY" in sym: pip = 0.01
    elif sym == "XAUUSD": pip = 0.10
    elif sym == "XAGUSD": pip = 0.01
    else: pip = 0.0001
    dist_pips = abs(entry - sl) / pip
    if dist_pips > float(cap_pips):
        return GuardResult(False, f"SL {dist_pips:.1f}p > cap {cap_pips}p for {symbol}")
    return GuardResult(True)


def check_news_blackout(symbol: str, news) -> GuardResult:
    in_bl, ev = news.in_blackout(symbol)
    if in_bl and ev:
        return GuardResult(False, f"news blackout — {ev.currency} {ev.title} at {ev.time_utc.isoformat()}")
    return GuardResult(True)


def _parse_hhmm(s: str) -> time:
    hh, mm = s.split(":")
    return time(int(hh), int(mm), tzinfo=timezone.utc)


def check_session(cfg, now: datetime | None = None) -> GuardResult:
    """Session guard for FX / Gold.

    Blocks new trades outside the configured UTC windows and during the
    weekend blackout (Fri 22:00 UTC → Sun 22:00 UTC).
    """
    sess = cfg.raw.get("sessions") if hasattr(cfg, "raw") else None
    if not sess or not sess.get("enabled"):
        return GuardResult(True)

    now = now or datetime.now(timezone.utc)

    if sess.get("weekend_blackout", True):
        wd = now.weekday()          # Mon=0 … Sun=6
        t = now.timetz().replace(tzinfo=timezone.utc)
        if wd == 5:                 # Saturday — always closed
            return GuardResult(False, "session closed — weekend blackout (Saturday)")
        if wd == 4 and t >= time(22, 0, tzinfo=timezone.utc):   # Fri ≥ 22:00
            return GuardResult(False, "session closed — Friday post-22:00 UTC")
        if wd == 6 and t < time(22, 0, tzinfo=timezone.utc):    # Sun < 22:00
            return GuardResult(False, "session closed — Sunday pre-22:00 UTC")

    windows = sess.get("windows") or []
    if not windows:
        return GuardResult(True)

    t_now = now.timetz().replace(tzinfo=timezone.utc)
    for w in windows:
        try:
            start = _parse_hhmm(w["start"])
            end = _parse_hhmm(w["end"])
        except Exception:
            continue
        # Handle window that crosses midnight (start > end)
        if start <= end:
            if start <= t_now <= end:
                return GuardResult(True)
        else:
            if t_now >= start or t_now <= end:
                return GuardResult(True)
    names = ",".join(w.get("name", "?") for w in windows)
    return GuardResult(False, f"session closed — outside windows [{names}]")


# ---- combined gate ------------------------------------------------------
def gate_new_trade(
    state: RiskState,
    cfg,
    symbol: str,
    spread_pips: float,
    news,
    spread_pct: float | None = None,
    entry: float | None = None,
    sl: float | None = None,
) -> GuardResult:
    if state.kill_switch_engaged:
        return GuardResult(False, f"kill-switch engaged: {state.kill_reason}")

    checks = [
        (check_daily_loss(state, cfg), "daily_loss"),
        (check_weekly_loss(state, cfg), "weekly_loss"),
        (check_max_positions(state, cfg), "max_positions"),
        (check_session(cfg), "session"),
        (check_spread(symbol, spread_pips, cfg, spread_pct=spread_pct), "spread"),
        (check_news_blackout(symbol, news) if cfg.news.get("enabled") else GuardResult(True), "news"),
    ]
    if entry is not None and sl is not None:
        checks.append((check_sl_size(symbol, entry, sl, cfg), "sl_size"))

    for check, label in checks:
        if not check.ok:
            if label in ("daily_loss", "weekly_loss"):
                state.kill_switch_engaged = True
                state.kill_reason = check.reason
                state.triggered_reasons.append(f"kill:{label}:{check.reason}")
                logger.error(f"KILL SWITCH engaged: {check.reason}")
            return check
    return GuardResult(True)


def record_close(state: RiskState, realized_pnl: float) -> None:
    state.day_realized_pnl += realized_pnl
    state.week_realized_pnl += realized_pnl
