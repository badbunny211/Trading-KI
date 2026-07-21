"""Trading-KI main loop.

Startup:
    python -m src.main

Runs three things in one process:

  * APScheduler BackgroundScheduler polling the market every N seconds
    (config.schedule.poll_interval_seconds).
  * Flask web dashboard on config.web.host:port.
  * The trading engine's ``Engine`` orchestrating everything.

The web dashboard can enable/disable AI auto-execution and trigger an
emergency stop without editing YAML.
"""

from __future__ import annotations

import signal as _signal
import sys
import threading
from collections import deque
from datetime import datetime, timezone
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from loguru import logger

from .analysis.signal import Signal, build_signal
from .config import Config, effective_live, load_config
from .data.mt5_feed import build_feed
from .data.news_feed import NewsFeed
from .execution.paper import PaperBroker
from .notify.pushover import Notifier
from .patterns_engine.user_patterns import load_patterns
from .risk import guards as G
from .risk.position_sizer import calc_lot_size


class Engine:
    """Central orchestrator. Thread-safe read accessors used by the web UI."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.feed = build_feed(cfg)
        self.news = NewsFeed(cfg)
        self.notifier = Notifier(cfg)
        self.user_patterns = load_patterns(cfg.root / "patterns")

        # Two-key launch. `live` = both keys turned in config.
        # `auto_execute` = runtime toggle from web UI; default matches config.
        self.live = effective_live(cfg)
        self.auto_execute: bool = self.live  # only meaningful in live mode
        self.lock = threading.RLock()

        if self.live:
            from .execution.mt5_broker import MT5Broker
            self.broker: Any = MT5Broker(cfg)
            logger.warning("LIVE trading enabled — real orders may be sent.")
        else:
            journal = cfg.root / cfg.logging_cfg.get("trade_journal", "logs/trades.jsonl")
            self.broker = PaperBroker(starting_equity=10_000.0, journal_path=journal)
            logger.info(f"paper mode — starting equity 10 000 USD, journal={journal}")

        self.risk_state = G.new_state(self.broker.account_equity())

        # Ring buffers for the dashboard
        self.recent_signals: deque[Signal] = deque(maxlen=50)
        self.recent_events: deque[dict[str, Any]] = deque(maxlen=100)
        self.started_at = datetime.now(timezone.utc)
        self._scheduler: BackgroundScheduler | None = None

    # ---- runtime controls exposed to the web UI --------------------------
    def set_auto_execute(self, enabled: bool) -> tuple[bool, str]:
        """Turn AI auto-trading on/off at runtime.

        Enabling only succeeds if both YAML keys are already set — the web
        UI is deliberately not allowed to bypass the config-level safety.
        """
        with self.lock:
            if enabled and not self.live:
                return (False,
                        "cannot enable auto-execution: config trading_mode must be "
                        "'live' AND live_execution_confirmed must be true.")
            self.auto_execute = bool(enabled)
            self._log_event("auto_execute", f"auto_execute set to {self.auto_execute}")
            logger.warning(f"AUTO-EXECUTE {'ON' if self.auto_execute else 'OFF'}")
            return True, f"auto_execute={self.auto_execute}"

    def emergency_stop(self, reason: str = "manual") -> None:
        """Trip the kill-switch immediately. New trades blocked until rollover."""
        with self.lock:
            self.risk_state.kill_switch_engaged = True
            self.risk_state.kill_reason = f"emergency stop: {reason}"
            self.auto_execute = False
            self._log_event("emergency_stop", reason)
            logger.error(f"EMERGENCY STOP: {reason}")
            self.notifier.guard(f"Emergency stop triggered: {reason}")

    def reset_kill_switch(self) -> None:
        with self.lock:
            self.risk_state.kill_switch_engaged = False
            self.risk_state.kill_reason = ""
            self._log_event("kill_reset", "kill switch reset by user")
            logger.warning("kill switch reset by user request")

    def snapshot(self) -> dict[str, Any]:
        """Thread-safe read of everything the dashboard cares about."""
        with self.lock:
            equity = self._safe(self.broker.account_equity, default=0.0)
            open_positions = self._safe(self._positions_view, default=[])
            return {
                "started_at":     self.started_at.isoformat(),
                "now":            datetime.now(timezone.utc).isoformat(),
                "mode":           self.cfg.trading_mode,
                "live":           self.live,
                "auto_execute":   self.auto_execute,
                "symbols":        list(self.cfg.symbols),
                "timeframes":     dict(self.cfg.timeframes),
                "equity":         float(equity),
                "risk": {
                    "day_pnl":         self.risk_state.day_realized_pnl,
                    "week_pnl":        self.risk_state.week_realized_pnl,
                    "trades_today":    self.risk_state.trades_today,
                    "open_positions":  self.risk_state.open_positions,
                    "kill_switch":     self.risk_state.kill_switch_engaged,
                    "kill_reason":     self.risk_state.kill_reason,
                    "day_start_equity": self.risk_state.day_start_equity,
                    "week_start_equity": self.risk_state.week_start_equity,
                    "limits": dict(self.cfg.risk),
                },
                "recent_signals":  [s.to_dict() for s in list(self.recent_signals)[-20:]][::-1],
                "recent_events":   list(self.recent_events)[-30:][::-1],
                "positions":       open_positions,
                "patterns":        [{"name": p.name, "symbols": p.symbols,
                                     "direction": p.direction, "path": str(p.path.name)}
                                    for p in self.user_patterns],
            }

    def _positions_view(self) -> list[dict[str, Any]]:
        if isinstance(self.broker, PaperBroker):
            return [{"id": p.id, "symbol": p.symbol, "direction": p.direction,
                     "entry": p.entry, "sl": p.stop_loss, "tp": p.take_profit,
                     "lots": p.lots, "opened": p.time_opened.isoformat()}
                    for p in self.broker.positions.values()]
        # MT5 broker: query live positions
        try:
            import MetaTrader5 as mt5  # type: ignore
            pos = mt5.positions_get() or []
            return [{"id": p.ticket, "symbol": p.symbol,
                     "direction": "long" if p.type == mt5.ORDER_TYPE_BUY else "short",
                     "entry": p.price_open, "sl": p.sl, "tp": p.tp,
                     "lots": p.volume, "opened": datetime.fromtimestamp(p.time, tz=timezone.utc).isoformat()}
                    for p in pos]
        except Exception:
            return []

    @staticmethod
    def _safe(fn, default):
        try:
            return fn()
        except Exception:
            return default

    def _log_event(self, kind: str, message: str) -> None:
        self.recent_events.append({
            "time_utc": datetime.now(timezone.utc).isoformat(),
            "kind": kind,
            "message": message,
        })

    # ---- lifecycle -------------------------------------------------------
    def start(self) -> None:
        self.feed.connect()
        try:
            self.news.economic_events(force=True)
        except Exception as e:
            logger.warning(f"news warmup failed: {e}")

        sched = BackgroundScheduler(timezone="UTC")
        poll = int(self.cfg.schedule["poll_interval_seconds"])
        news_min = int(self.cfg.schedule["news_refresh_minutes"])
        sched.add_job(self._tick, "interval", seconds=poll, id="tick", max_instances=1)
        sched.add_job(self._refresh_news, "interval", minutes=news_min, id="news")
        sched.add_job(self._daily_summary, "cron", hour=21, minute=0, id="daily")
        sched.start()
        self._scheduler = sched
        logger.info(f"Engine started, poll every {poll}s.")

    def stop(self) -> None:
        logger.info("engine shutdown requested")
        if self._scheduler:
            try:
                self._scheduler.shutdown(wait=False)
            except Exception:
                pass
        try:
            self.feed.shutdown()
        except Exception:
            pass

    # ---- scheduled jobs --------------------------------------------------
    def _refresh_news(self) -> None:
        try:
            self.news.economic_events(force=True)
        except Exception as e:
            logger.warning(f"news refresh failed: {e}")

    def _daily_summary(self) -> None:
        try:
            self.notifier.daily_summary(
                equity=self.broker.account_equity(),
                pnl=self.risk_state.day_realized_pnl,
                trades=self.risk_state.trades_today,
            )
        except Exception as e:
            logger.warning(f"daily summary failed: {e}")

    def _tick(self) -> None:
        try:
            equity = self.broker.account_equity()
            G.roll_over(self.risk_state, equity)
            for symbol in self.cfg.symbols:
                self._process_symbol(symbol)
        except Exception as e:
            logger.exception(f"tick failed: {e}")
            self._log_event("error", f"tick exception: {e!r}")
            self.notifier.error(f"tick exception: {e!r}")

    def _process_symbol(self, symbol: str) -> None:
        cfg = self.cfg
        tf_entry = cfg.timeframes["entry"]
        tf_trend = cfg.timeframes["trend"]

        try:
            df_entry = self.feed.bars(symbol, tf_entry, n=max(600, cfg.strategy["ema_trend"] + 50))
            df_trend = self.feed.bars(symbol, tf_trend, n=max(400, cfg.strategy["ema_trend"] + 20))
            info = self.feed.symbol_info(symbol)
        except Exception as e:
            logger.warning(f"{symbol}: data fetch failed: {e}")
            return

        # 1. mark-to-market paper positions
        if isinstance(self.broker, PaperBroker):
            for p in self.broker.mark_to_market(symbol, df_entry.iloc[-1]):
                G.record_close(self.risk_state, p.realized_pnl)
                self._log_event("close", f"{p.symbol} {p.close_reason} PnL={p.realized_pnl:+.2f}")
                if cfg.notifications.get("send_trades_closed", True):
                    self.notifier.trade_closed(p.symbol, p.realized_pnl, p.close_reason)

        # 2. news sentiment (best-effort)
        base = symbol[:3]
        sentiment = 0.0
        if cfg.news.get("enabled"):
            try:
                sentiment = self.news.sentiment(base)
            except Exception as e:
                logger.debug(f"{symbol}: sentiment failed: {e}")

        # 3. signal
        signal = build_signal(
            symbol=symbol,
            df_entry=df_entry,
            df_trend=df_trend,
            cfg=cfg,
            user_patterns=self.user_patterns,
            news_sentiment=sentiment,
        )
        if signal is None:
            return

        with self.lock:
            self.recent_signals.append(signal)
            self._log_event("signal", f"{signal.symbol} {signal.direction} @ {signal.entry:.5f}")

        # 4. guards
        gate = G.gate_new_trade(
            state=self.risk_state, cfg=cfg, symbol=symbol,
            spread_pips=info.spread_pips, news=self.news,
        )
        if not gate.ok:
            logger.info(f"{symbol}: signal suppressed — {gate.reason}")
            self._log_event("blocked", f"{symbol}: {gate.reason}")
            if cfg.notifications.get("send_signals", True):
                self.notifier.guard(f"{symbol}: {gate.reason}")
            return

        # 5. size
        lots = calc_lot_size(
            account_equity=self.broker.account_equity(),
            account_currency=self.broker.account_currency(),
            risk_pct=float(cfg.risk["risk_per_trade_pct"]),
            stop_distance_price=abs(signal.entry - signal.stop_loss),
            info=info,
        )
        if lots <= 0:
            logger.info(f"{symbol}: lot size 0 — skipping")
            return

        # 6. signal notification (always sent even if we won't execute)
        if cfg.notifications.get("send_signals", True):
            self.notifier.signal(signal)

        # 7. execution
        if self.live and self.auto_execute:
            result = self.broker.open(signal, lots, info)
            if result and result.ok:
                self.risk_state.open_positions = self.broker.open_positions_count()
                self.risk_state.trades_today += 1
                self._log_event("open", f"MT5 {signal.symbol} {signal.direction} {lots}lot")
                if cfg.notifications.get("send_trades_opened", True):
                    self.notifier.trade_opened(signal, lots)
        elif not self.live:
            pos = self.broker.open(signal, lots, info)
            if pos:
                self.risk_state.open_positions = self.broker.open_positions_count()
                self.risk_state.trades_today += 1
                self._log_event("open", f"paper {signal.symbol} {signal.direction} {lots}lot")
                if cfg.notifications.get("send_trades_opened", True):
                    self.notifier.trade_opened(signal, lots)
        else:
            # Live mode but auto_execute is off — signal only
            self._log_event("signal_only",
                            f"{signal.symbol} {signal.direction} (auto_execute off)")


def main() -> None:
    cfg = load_config()
    logger.info(f"Trading-KI starting. mode={cfg.trading_mode} "
                f"live_confirmed={cfg.live_execution_confirmed}")

    engine = Engine(cfg)
    engine.start()

    # Web dashboard runs on the main thread; engine on background threads.
    from .web.app import create_app
    app = create_app(engine, cfg)

    host = cfg.raw.get("web", {}).get("host", "127.0.0.1")
    port = int(cfg.raw.get("web", {}).get("port", 8080))
    logger.info(f"web dashboard: http://{host}:{port}")

    for s in (_signal.SIGINT, _signal.SIGTERM):
        _signal.signal(s, lambda *_: (engine.stop(), sys.exit(0)))

    # Flask's dev server is fine for a personal single-user dashboard.
    app.run(host=host, port=port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
