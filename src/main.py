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
from .analysis.chart_analyzer import ChartRead, analyze as analyze_chart
from .analysis.cooldown import CooldownTracker, build_reason
from .analysis.day_ranker import rank_symbol, build_summary, Ranked
from .analysis.reversal_detector import detect_reversal
from .config import Config, effective_live, load_config
from .dashboard.server import start_dashboard
from .dashboard.state import BrokerStatus, DashboardState, SymbolCard
from .data.news_feed import NewsFeed
from .data.tradingview_feed import TradingViewFeed, build_feed as build_tv_feed
from .execution.paper import PaperBroker
from .notify.pushover import Notifier
from .patterns_engine.user_patterns import load_patterns
from .risk import guards as G
from .risk.order_validator import validate_order
from .risk.position_sizer import calc_lot_size


class Engine:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.feed = build_tv_feed(cfg)
        self.news = NewsFeed(cfg)
        self.state = DashboardState()
        # Notifier gets the state so it can publish push status live.
        self.notifier = Notifier(cfg, state=self.state)
        self.user_patterns = load_patterns(cfg.root / "patterns")

        self.live = effective_live(cfg)
        if self.live:
            from .execution.mt5_broker import MT5Broker
            self.broker: object = MT5Broker(cfg)
            try:
                self.broker.connect()  # type: ignore[attr-defined]
            except Exception as e:
                logger.error(f"MT5 connect failed: {e!r}")
                self.state.set_broker(BrokerStatus(
                    kind="mt5", connected=False, last_error=str(e),
                ))
                raise
            self._publish_broker_status()
            logger.warning("LIVE trading confirmed in config — awaits dashboard AUTO switch too.")
        else:
            journal = cfg.root / cfg.logging_cfg.get("trade_journal", "logs/trades.jsonl")
            self.broker = PaperBroker(
                starting_equity=10_000.0,
                journal_path=journal,
            )
            self.state.set_broker(BrokerStatus(
                kind="paper", connected=True, broker="Paper Broker",
                server="in-process", balance=10_000.0, currency="USD",
            ))
            logger.info(f"paper mode — starting equity 10 000 USD, journal={journal}")

        self.risk_state = G.new_state(self.broker.account_equity())  # type: ignore[attr-defined]

        # Macro snapshot cached between ticks
        self._macro: dict[str, Any] = {}

        # Cooldown tracker — rate-limits signals per symbol
        sig_cfg = (cfg.raw.get("signals") or {})
        self._cooldown = CooldownTracker(
            min_minutes_per_symbol=int(sig_cfg.get("cooldown_minutes_per_symbol", 60)),
            max_per_day=int(sig_cfg.get("max_signals_per_day", 20)),
        )
        self._min_confidence = float(sig_cfg.get("min_confidence", 0.75))
        self._only_grade_a_b = bool(sig_cfg.get("only_grade_a_b", True))

        # Dashboard bootstrap
        self.state.set_meta(trading_mode=cfg.trading_mode,
                            live_execution_confirmed=cfg.live_execution_confirmed)
        for s in cfg.symbols:
            self.state.upsert_symbol(SymbolCard(symbol=s))

    # ---- lifecycle --------------------------------------------------------
    def start(self) -> None:
        self.feed.connect()
        if isinstance(self.feed, TradingViewFeed):
            self.state.set_data_source(self.feed.last_source, False)
        try:
            self.news.economic_events(force=True)
        except Exception as e:
            logger.warning(f"news warmup failed: {e}")

        self._refresh_macro()

        if self.cfg.raw.get("dashboard", {}).get("enabled", True):
            self._http = start_dashboard(self.state, self.cfg)
            self.state.log_event("startup", "dashboard listening")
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
        # Dashboard-driven side-effects first
        if self.state.consume_kill_release():
            if self.risk_state.kill_switch_engaged:
                logger.warning("dashboard released kill-switch")
                self.state.log_event("guard", "kill-switch released via dashboard")
            self.risk_state.kill_switch_engaged = False
            self.risk_state.kill_reason = ""
        if self.state.consume_test_push():
            ok = self.notifier.test()
            self.state.log_event("dashboard", f"test push {'sent' if ok else 'failed'}")
        if self.state.consume_mt5_ping():
            self._publish_broker_status()
            self.state.log_event("dashboard", "MT5 status refreshed")
        if self.state.emergency_stopped:
            self.risk_state.kill_switch_engaged = True
            self.risk_state.kill_reason = "EMERGENCY_STOP"
            return

        try:
            equity = self.broker.account_equity()  # type: ignore[attr-defined]
            G.roll_over(self.risk_state, equity)
            # Session state to state + rank booster
            sess = G.check_session(self.cfg)
            session_open = sess.ok
            session_name = "London/NY" if session_open else "Closed"
            self.state.set_session(open_=session_open, name=session_name,
                                   reason=sess.reason if not session_open else "")

            ranked_items: list[Ranked] = []
            for symbol in self.cfg.symbols:
                r = self._process_symbol(symbol, session_open=session_open,
                                         session_name=session_name)
                if r is not None:
                    ranked_items.append(r)
            self.state.set_ranking(build_summary(ranked_items))
            self._publish_account(equity)
            # Datenquellen-Status: Live-Ergebnis darf nicht durch ein einzelnes
            # fehlschlagendes Symbol zu Mock zurueckfallen. Wir zeigen die
            # zuletzt ERFOLGREICHE Live-Quelle.
            if isinstance(self.feed, TradingViewFeed):
                cur = self.feed.last_source
                any_live_symbol = any(
                    (self.state.json().get("symbols") or {}).get(s, {}).get("price")
                    for s in self.cfg.symbols
                )
                # Wenn irgendein Symbol Live-Preise geliefert hat, bevorzugen wir
                # die Live-Quelle statt eines final gemockten Symbols.
                if self.feed.last_fetch_ok:
                    self.state.set_data_source(cur, True)
                elif any_live_symbol and cur == "mock":
                    # Behalte die vorher gesetzte Live-Quelle bei
                    pass
                else:
                    self.state.set_data_source(cur, False)
        except Exception as e:
            logger.exception(f"tick failed: {e}")
            self.notifier.error(f"tick exception: {e!r}")
            self.state.log_event("error", f"tick: {e!r}")

    # ---- per-symbol -------------------------------------------------------
    def _process_symbol(self, symbol: str, session_open: bool = True,
                        session_name: str | None = None) -> Ranked | None:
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
            return None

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

        # 3. signal + chart read
        ranked: Ranked | None = None
        if use_tv:
            signal, read = build_tv_signal(
                symbol=symbol, snapshot=snap, mtf=mtf, cfg=cfg,
                user_patterns=self.user_patterns, news_sentiment=sentiment,
                macro=self._macro,
            )
            series: list[list[float]] = []
            if (self.cfg.raw.get("dashboard") or {}).get("show_intraday", True):
                try:
                    series = self.feed.intraday_series(symbol)
                except Exception as e:
                    logger.debug(f"{symbol}: intraday fetch failed: {e!r}")
            # Live-Reversal-Analyse — sagt dem Nutzer wann/warum drehen
            try:
                reversal = detect_reversal(snap, mtf, cfg)
            except Exception as e:
                logger.debug(f"{symbol}: reversal detection failed: {e!r}")
                reversal = None
            self._publish_card(symbol, snap.price, read, series=series, reversal=reversal)
            # Always rank (even when signal is None) so the dashboard
            # can display "why this symbol didn't make the cut today".
            ranked = rank_symbol(
                symbol,
                snapshot=snap, mtf=mtf, read=read, cfg=cfg,
                spread_pct=getattr(info, "spread_pct", None),
                session_open=session_open, session_name=session_name,
            )
        else:
            signal = build_signal(
                symbol=symbol,
                df_entry=df_entry, df_trend=df_trend, cfg=cfg,
                user_patterns=self.user_patterns, news_sentiment=sentiment,
            )
            read = None

        if signal is None:
            return ranked

        # 3b. Confidence + Grade + Cooldown — Rate-Limiting BEVOR wir guards laufen
        if ranked is not None:
            if self._only_grade_a_b and ranked.grade not in ("A", "B"):
                logger.debug(f"{symbol}: below Grade A/B ({ranked.grade}) — skipping")
                return ranked
            if ranked.score < self._min_confidence:
                logger.debug(f"{symbol}: confidence {ranked.score:.2%} < {self._min_confidence:.0%}")
                return ranked
        can, why = self._cooldown.can_fire(symbol)
        if not can:
            self.state.log_event("cooldown", f"{symbol}: {why}")
            return ranked

        # 4. guards
        gate = G.gate_new_trade(
            state=self.risk_state,
            cfg=cfg,
            symbol=symbol,
            spread_pips=info.spread_pips,
            news=self.news,
            spread_pct=getattr(info, "spread_pct", None),
            entry=signal.entry,
            sl=signal.stop_loss,
        )
        if not gate.ok:
            logger.info(f"{symbol}: signal suppressed — {gate.reason}")
            self.state.log_event("guard", f"{symbol}: {gate.reason}")
            if self.cfg.notifications.get("send_signals", True):
                self.notifier.guard(f"{symbol}: {gate.reason}")
            return ranked

        # 5. size — respekt user-eingegebenes Kapital + Risiko-Prozent
        user_cap = self.state.user_capital
        effective_equity = user_cap if user_cap else self.broker.account_equity()  # type: ignore[attr-defined]
        effective_risk_pct = self.state.user_risk_pct or float(cfg.risk["risk_per_trade_pct"])
        lots = calc_lot_size(
            account_equity=effective_equity,
            account_currency=self.broker.account_currency(),  # type: ignore[attr-defined]
            risk_pct=effective_risk_pct,
            stop_distance_price=abs(signal.entry - signal.stop_loss),
            info=info,
        )
        if lots <= 0:
            logger.info(f"{symbol}: lot size 0 — skipping")
            return ranked

        # 5b. Harte Pre-Order-Validierung: 1–2 % Risk-Cap + RR-Konsistenz.
        val = validate_order(
            symbol=signal.symbol, direction=signal.direction,
            entry=signal.entry, stop_loss=signal.stop_loss,
            take_profit=signal.take_profit, lots=lots,
            account_equity=effective_equity,
            info=info, cfg=cfg,
        )
        if not val.ok:
            logger.warning(f"{symbol}: order blocked by validator — {val.reason}")
            self.state.log_event("guard", f"{symbol}: validator blocked — {val.reason}")
            if cfg.notifications.get("send_signals", True):
                self.notifier.guard(f"{symbol}: order blocked — {val.reason}")
            return ranked

        # 6. notify + (maybe) execute
        reason = build_reason(ranked) if ranked else "signal"
        if cfg.notifications.get("send_signals", True):
            headline = read.headline() if read else ""
            self.notifier.signal(signal, extra=headline)
        self._cooldown.mark_fired(symbol)
        self.state.log_signal({
            "symbol": signal.symbol, "direction": signal.direction,
            "entry": signal.entry, "stop_loss": signal.stop_loss,
            "take_profit": signal.take_profit, "confidence": signal.confidence,
            "rr": signal.rr, "regime": (read.regime if read else ""),
            "reason": reason,
            "risk_pct": val.risk_pct, "risk_money": val.risk_money,
            "lots": lots,
            "grade": (ranked.grade if ranked else ""),
            "grade_score": (ranked.score if ranked else 0.0),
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
        return ranked

    # ---- broker status ---------------------------------------------------
    def _publish_broker_status(self) -> None:
        """Refresh MT5 (or Paper) broker status into the dashboard state."""
        if isinstance(self.broker, PaperBroker):
            self.state.set_broker(BrokerStatus(
                kind="paper", connected=True, broker="Paper Broker",
                server="in-process",
                balance=float(self.broker.account_equity()),
                currency=self.broker.account_currency(),
            ))
            return
        # MT5 path — pull account info live.
        try:
            import MetaTrader5 as mt5  # type: ignore
            acc = mt5.account_info()
            if acc is None:
                self.state.set_broker(BrokerStatus(
                    kind="mt5", connected=False,
                    last_error=f"account_info None: {mt5.last_error()!r}",
                ))
                return
            self.state.set_broker(BrokerStatus(
                kind="mt5", connected=True,
                broker=str(getattr(acc, "company", "") or ""),
                server=str(getattr(acc, "server", "") or ""),
                login=int(getattr(acc, "login", 0) or 0) or None,
                balance=float(getattr(acc, "balance", 0.0) or 0.0),
                currency=str(getattr(acc, "currency", "USD") or "USD"),
            ))
        except Exception as e:
            self.state.set_broker(BrokerStatus(
                kind="mt5", connected=False, last_error=str(e),
            ))

    # ---- dashboard publishing --------------------------------------------
    def _publish_card(
        self,
        symbol: str,
        price: float,
        read: ChartRead,
        series: list[list[float]] | None = None,
        reversal=None,
    ) -> None:
        series = series or []
        day_change_pct: float | None = None
        if len(series) >= 2 and series[0][1]:
            day_change_pct = (series[-1][1] - series[0][1]) / series[0][1] * 100.0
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
            intraday=series,
            day_change_pct=day_change_pct,
        )
        if reversal is not None:
            card.reversal_direction = reversal.expected_direction
            card.reversal_score = float(reversal.score)
            card.reversal_note = reversal.note
            card.suggested_order = dict(reversal.suggested_order)
        self.state.upsert_symbol(card)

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
    Engine(cfg).start()


if __name__ == "__main__":
    main()
