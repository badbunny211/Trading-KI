"""Trading-KI main loop — 24/7 via TradingView MCP.

Startup:
    python -m src.main

The scheduler polls the market every N seconds (config.schedule
poll_interval_seconds). On each tick we:

    1. Refresh account equity (roll over daily / weekly buckets).
    2. Refresh news calendar + macro (BTC pulse) occasionally.
    3. For each symbol:
       a. Fetch TV snapshot + MTF context.
       b. Run the chart analyzer (regime + entry idea).
       c. Update dashboard card.
       d. Build a signal (tv_signal or legacy).
       e. Run risk guards.
       f. Size the position, place order, notify.

The dashboard runs on a background thread and controls two live-only
switches: auto-trading ON/OFF and kill-switch release.
"""

from __future__ import annotations

import signal as _signal
import sys
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger
from loguru import logger

from .analysis.signal import build_signal
from .analysis.tv_signal import build_tv_signal
from .analysis.chart_analyzer import ChartRead
from .analysis.reversal_detector import ReversalRead
from .chat_context import load as load_chat_context, format_summary as format_chat_summary
from .config import Config, effective_live, load_config
from .dashboard.server import start_dashboard
from .dashboard.state import DashboardState, SymbolCard
from .data.news_feed import NewsFeed
from .data.tradingview_feed import TradingViewFeed, build_feed as build_tv_feed
from .execution.paper import PaperBroker
from .notify import build_notifier
from .patterns_engine.user_patterns import load_patterns
from .risk import guards as G
from .risk.position_sizer import calc_lot_size


class Engine:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.feed = build_tv_feed(cfg)
        self.news = NewsFeed(cfg)
        self.notifier = build_notifier(cfg)
        self.user_patterns = load_patterns(cfg.root / "patterns")
        self.state = DashboardState()
        # Deduplicate reversal alerts — one push per symbol+direction until it flips.
        self._last_reversal_key: dict[str, str] = {}

        self.live = effective_live(cfg)
        if self.live:
            from .execution.mt5_broker import MT5Broker
            self.broker: object = MT5Broker(cfg)
            logger.warning("LIVE trading confirmed in config — awaits dashboard AUTO switch too.")
        else:
            journal = cfg.root / cfg.logging_cfg.get("trade_journal", "logs/trades.jsonl")
            self.broker = PaperBroker(
                starting_equity=10_000.0,
                journal_path=journal,
            )
            logger.info(f"paper mode — starting equity 10 000 USD, journal={journal}")

        self.risk_state = G.new_state(self.broker.account_equity())  # type: ignore[attr-defined]

        # Macro snapshot cached between ticks
        self._macro: dict[str, Any] = {}

        # Dashboard bootstrap
        self.state.set_meta(trading_mode=cfg.trading_mode,
                            live_execution_confirmed=cfg.live_execution_confirmed)
        for s in cfg.symbols:
            self.state.upsert_symbol(SymbolCard(symbol=s))

    # ---- lifecycle --------------------------------------------------------
    def start(self) -> None:
        self.feed.connect()
        try:
            self.news.economic_events(force=True)
        except Exception as e:
            logger.warning(f"news warmup failed: {e}")

        self._refresh_macro()

        if self.cfg.raw.get("dashboard", {}).get("enabled", True):
            self._http = start_dashboard(self.state, self.cfg)
            self.state.log_event("startup", "dashboard listening")
            self._maybe_open_browser()
        else:
            self._http = None

        sched = BackgroundScheduler(timezone="UTC")
        poll = int(self.cfg.schedule["poll_interval_seconds"])
        news_min = int(self.cfg.schedule["news_refresh_minutes"])
        macro_min = int(self.cfg.schedule.get("macro_refresh_minutes", 15))
        sched.add_job(self._tick, IntervalTrigger(seconds=poll), id="tick")
        sched.add_job(self._refresh_news, IntervalTrigger(minutes=news_min), id="news")
        sched.add_job(self._refresh_macro, IntervalTrigger(minutes=macro_min), id="macro")
        sched.add_job(self._daily_summary, CronTrigger(hour=21, minute=0), id="daily")

        stop = _StopFlag()
        for s in (_signal.SIGINT, _signal.SIGTERM):
            _signal.signal(s, lambda *_: stop.trip())

        sched.start()
        logger.info(f"Engine started, poll every {poll}s. Ctrl-C to stop.")
        self.state.log_event("startup", "engine running")

        try:
            stop.wait()
        finally:
            self._shutdown(sched)

    def _maybe_open_browser(self) -> None:
        """Open the dashboard in the default browser if configured.

        Off by default so headless / server deployments don't crash trying
        to launch a browser. Turn on with ``dashboard.auto_open: true``.
        """
        dcfg = self.cfg.raw.get("dashboard") or {}
        if not dcfg.get("auto_open", False):
            return
        host = dcfg.get("host", "127.0.0.1")
        port = int(dcfg.get("port", 8080))
        # Localhost is friendlier in the URL bar than 0.0.0.0.
        display_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
        url = f"http://{display_host}:{port}/"
        import webbrowser
        try:
            if webbrowser.open(url, new=2):
                logger.info(f"dashboard opened in browser: {url}")
            else:
                logger.info(f"dashboard ready: open {url} in a browser")
        except Exception as e:
            logger.debug(f"webbrowser.open failed: {e!r} — open {url} manually")

    def _shutdown(self, sched) -> None:
        logger.info("shutting down…")
        try:
            sched.shutdown(wait=False)
        except Exception:
            pass
        try:
            self.feed.shutdown()
        except Exception:
            pass
        if self._http is not None:
            try:
                self._http.shutdown()
            except Exception:
                pass
        sys.exit(0)

    # ---- scheduled jobs ---------------------------------------------------
    def _refresh_news(self) -> None:
        try:
            self.news.economic_events(force=True)
        except Exception as e:
            logger.warning(f"news refresh failed: {e}")

    def _refresh_macro(self) -> None:
        if not isinstance(self.feed, TradingViewFeed):
            return
        try:
            self._macro = self.feed.bitcoin_pulse() or {}
        except Exception as e:
            logger.debug(f"macro refresh failed: {e!r}")

    def _daily_summary(self) -> None:
        try:
            equity = self.broker.account_equity()  # type: ignore[attr-defined]
            self.notifier.daily_summary(
                equity=equity,
                pnl=self.risk_state.day_realized_pnl,
                trades=self.risk_state.trades_today,
            )
        except Exception as e:
            logger.warning(f"daily summary failed: {e}")

    def _tick(self) -> None:
        if self.state.consume_kill_release():
            if self.risk_state.kill_switch_engaged:
                logger.warning("dashboard released kill-switch")
                self.state.log_event("guard", "kill-switch released via dashboard")
            self.risk_state.kill_switch_engaged = False
            self.risk_state.kill_reason = ""
        if self.state.emergency_stopped:
            self.risk_state.kill_switch_engaged = True
            self.risk_state.kill_reason = "EMERGENCY_STOP"
            return
        try:
            equity = self.broker.account_equity()  # type: ignore[attr-defined]
            G.roll_over(self.risk_state, equity)
            for symbol in self.cfg.symbols:
                self._process_symbol(symbol)
            self._publish_account(equity)
        except Exception as e:
            logger.exception(f"tick failed: {e}")
            self.notifier.error(f"tick exception: {e!r}")
            self.state.log_event("error", f"tick: {e!r}")

    # ---- per-symbol -------------------------------------------------------
    def _process_symbol(self, symbol: str) -> None:
        cfg = self.cfg
        tf_entry = cfg.timeframes["entry"]

        use_tv = isinstance(self.feed, TradingViewFeed)
        try:
            if use_tv:
                snap = self.feed.snapshot(symbol, tf_entry)
                mtf = self.feed.multi_timeframe(symbol)
                info = self.feed.symbol_info(symbol)
            else:
                df_entry = self.feed.bars(symbol, tf_entry, n=max(600, cfg.strategy["ema_trend"] + 50))
                df_trend = self.feed.bars(symbol, cfg.timeframes["trend"],
                                          n=max(400, cfg.strategy["ema_trend"] + 20))
                info = self.feed.symbol_info(symbol)
        except Exception as e:
            logger.warning(f"{symbol}: data fetch failed: {e}")
            self.state.log_event("error", f"{symbol}: data fetch failed: {e!r}")
            return

        # 1. mark-to-market paper positions
        if isinstance(self.broker, PaperBroker):
            if use_tv:
                # Build a synthetic bar from the latest snapshot for MtM only.
                import pandas as pd
                bar = pd.Series({"open": snap.open, "high": snap.high,
                                 "low": snap.low, "close": snap.price,
                                 "volume": snap.volume or 0.0})
                closed_now = self.broker.mark_to_market(symbol, bar)
            else:
                closed_now = self.broker.mark_to_market(symbol, df_entry.iloc[-1])
            for p in closed_now:
                G.record_close(self.risk_state, p.realized_pnl)
                self.state.log_event("trade_closed",
                                     f"{p.symbol} {p.close_reason} PnL {p.realized_pnl:+.2f}")
                if self.cfg.notifications.get("send_trades_closed", True):
                    self.notifier.trade_closed(p.symbol, p.realized_pnl, p.close_reason)

        # 2. news sentiment
        base = symbol[:3]
        sentiment = 0.0
        if cfg.news.get("enabled"):
            try:
                sentiment = self.news.sentiment(base)
            except Exception as e:
                logger.debug(f"{symbol}: sentiment failed: {e}")

        # 3. signal + chart read + reversal
        if use_tv:
            signal, read, reversal = build_tv_signal(
                symbol=symbol, snapshot=snap, mtf=mtf, cfg=cfg,
                user_patterns=self.user_patterns, news_sentiment=sentiment,
                macro=self._macro,
            )
            self._publish_card(symbol, snap.price, read, reversal)
            self._maybe_alert_reversal(symbol, reversal)
        else:
            signal = build_signal(
                symbol=symbol,
                df_entry=df_entry, df_trend=df_trend, cfg=cfg,
                user_patterns=self.user_patterns, news_sentiment=sentiment,
            )
            read = None
            reversal = None

        if signal is None:
            return

        # 4. guards
        gate = G.gate_new_trade(
            state=self.risk_state,
            cfg=cfg,
            symbol=symbol,
            spread_pips=info.spread_pips,
            news=self.news,
            spread_pct=getattr(info, "spread_pct", None),
        )
        if not gate.ok:
            logger.info(f"{symbol}: signal suppressed — {gate.reason}")
            self.state.log_event("guard", f"{symbol}: {gate.reason}")
            if self.cfg.notifications.get("send_signals", True):
                self.notifier.guard(f"{symbol}: {gate.reason}")
            return

        # 5. size
        lots = calc_lot_size(
            account_equity=self.broker.account_equity(),  # type: ignore[attr-defined]
            account_currency=self.broker.account_currency(),  # type: ignore[attr-defined]
            risk_pct=float(cfg.risk["risk_per_trade_pct"]),
            stop_distance_price=abs(signal.entry - signal.stop_loss),
            info=info,
        )
        if lots <= 0:
            logger.info(f"{symbol}: lot size 0 — skipping")
            return

        # 6. notify + (maybe) execute
        if cfg.notifications.get("send_signals", True):
            headline = read.headline() if read else ""
            self.notifier.signal(signal, extra=headline)
        self.state.log_signal({
            "symbol": signal.symbol, "direction": signal.direction,
            "entry": signal.entry, "stop_loss": signal.stop_loss,
            "take_profit": signal.take_profit, "confidence": signal.confidence,
            "rr": signal.rr, "regime": (read.regime if read else ""),
        })

        # Execution: require BOTH config live AND the dashboard toggle.
        auto_on = self.state.auto_trading_on
        may_execute_live = self.live and auto_on
        if may_execute_live:
            result = self.broker.open(signal, lots, info)  # type: ignore[attr-defined]
            if result and getattr(result, "ok", True):
                self.risk_state.open_positions = self.broker.open_positions_count()  # type: ignore[attr-defined]
                self.risk_state.trades_today += 1
                self.state.log_event("trade_opened",
                                     f"{symbol} {signal.direction} {lots} lot")
                if cfg.notifications.get("send_trades_opened", True):
                    self.notifier.trade_opened(signal, lots)
        else:
            # Paper fill (also runs when trading_mode=live but auto is OFF)
            pos = self.broker.open(signal, lots, info)  # type: ignore[attr-defined]
            if pos:
                self.risk_state.open_positions = self.broker.open_positions_count()  # type: ignore[attr-defined]
                self.risk_state.trades_today += 1
                self.state.log_event("trade_opened",
                                     f"{symbol} {signal.direction} {lots} lot (paper)")
                if cfg.notifications.get("send_trades_opened", True):
                    self.notifier.trade_opened(signal, lots)

    # ---- dashboard publishing --------------------------------------------
    def _publish_card(self, symbol: str, price: float, read: ChartRead,
                       reversal: ReversalRead | None) -> None:
        card = SymbolCard(
            symbol=symbol,
            price=price,
            regime=read.regime,
            direction=read.direction,
            confidence=read.confidence,
            entry=read.entry,
            stop_loss=read.stop_loss,
            take_profit=read.take_profit,
            rr=read.rr,
            tf_bias=read.tf_bias,
            macro_note=read.macro_note,
            warnings=list(read.warnings),
            reasons=list(read.reasons),
            reversal_direction=reversal.direction if reversal else "",
            reversal_confidence=reversal.confidence if reversal else 0.0,
            reversal_patterns=list(reversal.patterns) if reversal else [],
        )
        self.state.upsert_symbol(card)

    def _maybe_alert_reversal(self, symbol: str, reversal: ReversalRead | None) -> None:
        """Send an email alert when a fresh reversal crosses the threshold.

        A dedupe key of ``<direction>:<top-pattern>`` prevents flooding the
        inbox — we only alert again when the pattern *changes*.
        """
        if reversal is None or not reversal.direction:
            self._last_reversal_key.pop(symbol, None)
            return
        threshold = float(self.cfg.notifications.get("reversal_min_confidence", 0.55))
        if reversal.confidence < threshold:
            return
        if not self.cfg.notifications.get("send_reversals", True):
            return
        top = reversal.patterns[0] if reversal.patterns else "reversal"
        key = f"{reversal.direction}:{top}"
        if self._last_reversal_key.get(symbol) == key:
            return
        self._last_reversal_key[symbol] = key
        try:
            self.notifier.reversal(reversal)
        except Exception as e:
            logger.warning(f"{symbol}: reversal email failed: {e!r}")
        self.state.log_event(
            "reversal",
            f"{symbol} {reversal.direction} {int(reversal.confidence * 100)}% — {top}",
        )

    def _publish_account(self, equity: float) -> None:
        self.state.update_account(
            equity=equity,
            day_pnl=self.risk_state.day_realized_pnl,
            week_pnl=self.risk_state.week_realized_pnl,
            open_positions=self.risk_state.open_positions,
            trades_today=self.risk_state.trades_today,
            kill_switch_engaged=self.risk_state.kill_switch_engaged,
            kill_reason=self.risk_state.kill_reason,
        )


class _StopFlag:
    """Signal-driven blocking wait so the scheduler can run in a thread."""

    def __init__(self) -> None:
        import threading
        self._e = threading.Event()

    def trip(self) -> None:
        self._e.set()

    def wait(self) -> None:
        self._e.wait()


def main() -> None:
    cfg = load_config()
    logger.info(f"Trading-KI starting. mode={cfg.trading_mode} "
                f"live_confirmed={cfg.live_execution_confirmed} "
                f"source={(cfg.raw.get('data') or {}).get('source','tradingview_mcp')}")
    chat_ctx = load_chat_context(cfg.root)
    for line in format_chat_summary(chat_ctx).splitlines():
        logger.info(line)
    Engine(cfg).start()


if __name__ == "__main__":
    main()
