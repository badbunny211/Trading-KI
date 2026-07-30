"""TradingView-first signal builder.

Consumes ``TVSnapshot`` + ``TVMultiTimeframe`` from
``src.data.tradingview_feed`` and a ``ChartRead`` from ``chart_analyzer``,
and turns them into the same ``Signal`` dataclass the rest of the engine
already speaks. The output is ready for the risk gate and the position
sizer.
"""

from __future__ import annotations

from datetime import datetime, timezone

from loguru import logger

from .signal import Signal
from .chart_analyzer import ChartRead, analyze
from .reversal_detector import ReversalRead, detect as detect_reversal
from ..patterns_engine.user_patterns import UserPattern, evaluate as eval_user_pattern


def build_tv_signal(
    symbol: str,
    snapshot,
    mtf,
    cfg,
    user_patterns: list[UserPattern] | None = None,
    news_sentiment: float = 0.0,
    macro: dict | None = None,
) -> tuple[Signal | None, ChartRead, ReversalRead]:
    """Return (Signal | None, ChartRead, ReversalRead).

    ChartRead and ReversalRead are always returned so the dashboard/notifier
    can display them even when the confluence gate suppresses the trade.
    """
    read = analyze(snapshot, mtf, cfg, macro=macro)
    reversal = detect_reversal(snapshot, mtf, cfg)

    if not read.direction:
        return None, read, reversal

    # ---- detector confluence -------------------------------------------
    detectors, reasons = _collect_confluence(read, reversal, snapshot, mtf, symbol, user_patterns, cfg)
    min_conf = int(cfg.strategy.get("min_confluence", 2))
    if len(detectors) < min_conf:
        read.warnings.append(f"only {len(detectors)}/{min_conf} detectors agreed")
        return None, read, reversal

    # ---- news veto ------------------------------------------------------
    if read.direction == "long" and news_sentiment < -0.4:
        logger.debug(f"{symbol}: veto long — bearish news sentiment {news_sentiment}")
        read.warnings.append(f"news veto (sentiment {news_sentiment:.2f})")
        return None, read, reversal
    if read.direction == "short" and news_sentiment > 0.4:
        logger.debug(f"{symbol}: veto short — bullish news sentiment {news_sentiment}")
        read.warnings.append(f"news veto (sentiment {news_sentiment:.2f})")
        return None, read, reversal

    # ---- R:R guard ------------------------------------------------------
    min_rr = float(cfg.risk["min_rr_ratio"])
    if not read.rr or read.rr < min_rr:
        read.warnings.append(f"R:R {read.rr:.2f} < min {min_rr:.2f}")
        return None, read, reversal

    sig = Signal(
        time_utc=datetime.now(tz=timezone.utc),
        symbol=symbol,
        direction=read.direction,
        entry=read.entry,
        stop_loss=read.stop_loss,
        take_profit=read.take_profit,
        rr=read.rr,
        confidence=read.confidence,
        reasons=list(read.reasons) + reasons,
        detectors=detectors,
        news_sentiment=news_sentiment,
    )
    return sig, read, reversal


# ---------------------------------------------------------------------------
def _collect_confluence(
    read: ChartRead,
    reversal: ReversalRead,
    snapshot,
    mtf,
    symbol: str,
    user_patterns: list[UserPattern] | None,
    cfg,
) -> tuple[list[str], list[str]]:
    """Return (detector_names, extra_reason_strings)."""
    d: list[str] = []
    r: list[str] = []

    # reversal detector — counts as one detector when its direction matches
    # the ChartRead direction (bullish reversal ⇒ chart long; bearish ⇒ short)
    if reversal and reversal.direction:
        rev_maps_long = reversal.direction == "bullish" and read.direction == "long"
        rev_maps_short = reversal.direction == "bearish" and read.direction == "short"
        if rev_maps_long or rev_maps_short:
            d.append("reversal")
            top = reversal.patterns[0] if reversal.patterns else "reversal"
            r.append(f"reversal: {top} ({int(reversal.confidence * 100)}%)")

    ms = snapshot.market_structure or {}
    ind = snapshot.indicators or {}

    # tv_trend — market structure agrees
    trend = (ms.get("trend") or "").lower()
    if (read.direction == "long" and trend == "bullish") or \
       (read.direction == "short" and trend == "bearish"):
        d.append("tv_trend")
        r.append(f"TV market structure {trend}")

    # tv_momentum — RSI + MACD alignment
    rsi = (ind.get("rsi") or {}).get("value")
    macd_cross = (ind.get("macd") or {}).get("crossover", "").lower()
    if rsi is not None and macd_cross:
        long_ok = read.direction == "long" and rsi > 50 and macd_cross == "bullish"
        short_ok = read.direction == "short" and rsi < 50 and macd_cross == "bearish"
        if long_ok or short_ok:
            d.append("tv_momentum")
            r.append(f"RSI {rsi:.1f} + MACD {macd_cross}")

    # tv_recommendation — TradingView's own Buy/Sell verdict
    reco = snapshot.tv_recommendation or {}
    label = (reco.get("overall_signal") or "").lower()
    if label:
        if read.direction == "long" and "buy" in label:
            d.append("tv_recommendation")
            r.append(f"TV recommendation {label}")
        elif read.direction == "short" and "sell" in label:
            d.append("tv_recommendation")
            r.append(f"TV recommendation {label}")

    # mtf_alignment — weekly/daily agreement
    if mtf and mtf.aligned and mtf.trend != "mixed":
        if (read.direction == "long" and mtf.trend == "bullish") or \
           (read.direction == "short" and mtf.trend == "bearish"):
            d.append("mtf_alignment")
            r.append("MTF (W/D/4H/1H/15m) aligned")

    # chart_regime — the analyzer already ran; count it as one detector
    d.append("chart_regime")
    r.append(f"regime={read.regime}")

    # user_patterns — thin frames from the feed still allow rule eval
    if user_patterns:
        try:
            import pandas as pd
            price = float(snapshot.price)
            idx = pd.date_range(end=pd.Timestamp.utcnow(), periods=1, freq="15min")
            df = pd.DataFrame(
                {"open": [snapshot.open], "high": [snapshot.high],
                 "low": [snapshot.low], "close": [price],
                 "volume": [snapshot.volume or 0.0]}, index=idx,
            )
            for up in user_patterns:
                det = eval_user_pattern(up, symbol, df)
                if det.direction == read.direction:
                    d.append(f"user:{up.name}")
                    if det.reason:
                        r.append(det.reason)
        except Exception as e:  # pragma: no cover — defensive
            logger.debug(f"{symbol}: user pattern eval failed: {e!r}")

    # De-dupe preserving order
    seen: set[str] = set()
    out: list[str] = []
    for name in d:
        if name not in seen:
            out.append(name)
            seen.add(name)
    return out, r
