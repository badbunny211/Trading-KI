"""Trading-KI main loop.

Startup:
    python -m src.main

The scheduler polls the market every N seconds (config.schedule
poll_interval_seconds). On each tick we:

    1. Refresh account equity (roll over daily / weekly buckets).
    2. Refresh news calendar occasionally.
    3. For each symbol:
       a. Fetch trend + entry bars.
       b. Update paper positions (mark-to-market to check SL/TP).
       c. Build a signal.
       d. Run risk guards.
       e. Size the position, place order, notify.
"""

from __future__ import annotations

import signal as _signal
import sys
import time
from pathlib import Path

from apscheduler.schedulers.blocking import BlockingScheduler
from loguru import logger

from .analysis.signal import build_signal
from .config import Config, effective_live, load_config
from .data.mt5_feed import build_feed
from .data.news_feed import NewsFeed
from .execution.paper import PaperBroker
from .notify.pushover import Notifier
from .patterns_engine.user_patterns import load_patterns
from .risk import guards as G
from .risk.position_sizer import calc_lot_size


class Engine:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.feed = build_feed(cfg)
        self.news = NewsFeed(cfg)
        self.notifier = Notifier(cfg)
        self.user_patterns = load_patterns(cfg.root / "patterns")

        self.live = effective_live(cfg)
        if self.live:
            from .execution.mt5_broker import MT5Broker
            self.broker: object = MT5Broker(cfg)
            logger.warning("LIVE trading confirmed — real orders will be sent.")
        else:
            journal = cfg.root / cfg.logging_cfg.get("trade_journal", "logs/trades.jsonl")
            self.broker = PaperBroker(
                starting_equity=10_000.0,
                journal_path=journal,
            )
            logger.info(f"paper mode — starting equity 10 000 USD, journal={journal}")

        self.risk_state = G.new_state(self.broker.account_equity())  # type: ignore[attr-defined]

    def start(self) -> None:
        self.feed.connect()
        # Warm caches
        try:
            self.news.economic_events(force=True)
        except Exception as e:
            logger.warning(f"news warmup failed: {e}")

        sched = BlockingScheduler(timezone="UTC")
        poll = int(self.cfg.schedule["poll_interval_seconds"])
        news_min = int(self.cfg.schedule["news_refresh_minutes"])
        sched.add_job(self._tick, "interval", seconds=poll, next_run_time=None, id="tick")
        sched.add_job(self._refresh_news, "interval", minutes=news_min, id="news")
        sched.add_job(self._daily_summary, "cron", hour=21, minute=0, id="daily")

        for s in (_signal.SIGINT, _signal.SIGTERM):
            _signal.signal(s, lambda *_: self._shutdown(sched))

        logger.info(f"Engine started, poll every {poll}s. Ctrl-C to stop.")
        try:
            sched.start()
        except (KeyboardInterrupt, SystemExit):
            self._shutdown(sched)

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
        sys.exit(0)

    # ---- scheduled jobs ------------------------------------------------
    def _refresh_news(self) -> None:
        try:
            self.news.economic_events(force=True)
        except Exception as e:
            logger.warning(f"news refresh failed: {e}")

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
        try:
            equity = self.broker.account_equity()  # type: ignore[attr-defined]
            G.roll_over(self.risk_state, equity)
            for symbol in self.cfg.symbols:
                self._process_symbol(symbol)
        except Exception as e:
            logger.exception(f"tick failed: {e}")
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

        # 1. mark-to-market paper positions on the newest closed bar
        if isinstance(self.broker, PaperBroker):
            closed_now = self.broker.mark_to_market(symbol, df_entry.iloc[-1])
            for p in closed_now:
                G.record_close(self.risk_state, p.realized_pnl)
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

        # 4. guards
        gate = G.gate_new_trade(
            state=self.risk_state,
            cfg=cfg,
            symbol=symbol,
            spread_pips=info.spread_pips,
            news=self.news,
        )
        if not gate.ok:
            logger.info(f"{symbol}: signal suppressed — {gate.reason}")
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

        # 6. execute + notify
        if cfg.notifications.get("send_signals", True):
            self.notifier.signal(signal)

        if self.live:
            result = self.broker.open(signal, lots, info)                     # type: ignore[attr-defined]
            if result and result.ok:
                self.risk_state.open_positions = self.broker.open_positions_count()  # type: ignore[attr-defined]
                self.risk_state.trades_today += 1
                if cfg.notifications.get("send_trades_opened", True):
                    self.notifier.trade_opened(signal, lots)
        else:
            pos = self.broker.open(signal, lots, info)                        # type: ignore[attr-defined]
            if pos:
                self.risk_state.open_positions = self.broker.open_positions_count()  # type: ignore[attr-defined]
                self.risk_state.trades_today += 1
                if cfg.notifications.get("send_trades_opened", True):
                    self.notifier.trade_opened(signal, lots)


def main() -> None:
    cfg = load_config()
    logger.info(f"Trading-KI starting. mode={cfg.trading_mode} "
                f"live_confirmed={cfg.live_execution_confirmed}")
    Engine(cfg).start()


if __name__ == "__main__":
    main()
