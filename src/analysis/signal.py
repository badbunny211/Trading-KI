"""Signal generation with multi-timeframe + confluence + news filters."""

from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone

import pandas as pd
from loguru import logger

from . import indicators as ind
from .patterns import DETECTORS, Detection, NoSignal
from ..patterns_engine.user_patterns import UserPattern, evaluate as eval_user


@dataclass
class Signal:
    time_utc: datetime
    symbol: str
    direction: str          # "long" | "short"
    entry: float
    stop_loss: float
    take_profit: float
    rr: float               # reward-to-risk ratio
    confidence: float
    reasons: list[str]
    detectors: list[str]
    news_sentiment: float = 0.0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["time_utc"] = self.time_utc.isoformat()
        return d


def _trend_direction(df_trend: pd.DataFrame, s: dict) -> str:
    """Simple higher-timeframe trend filter using EMA200 slope + position."""
    trend = ind.ema(df_trend["close"], s["ema_trend"])
    if pd.isna(trend.iloc[-1]) or pd.isna(trend.iloc[-10]):
        return ""
    slope = trend.iloc[-1] - trend.iloc[-10]
    close = df_trend["close"].iloc[-1]
    if close > trend.iloc[-1] and slope > 0:
        return "long"
    if close < trend.iloc[-1] and slope < 0:
        return "short"
    return ""


def build_signal(
    symbol: str,
    df_entry: pd.DataFrame,
    df_trend: pd.DataFrame,
    cfg,
    user_patterns: list[UserPattern] | None = None,
    news_sentiment: float = 0.0,
) -> Signal | None:
    """Return a Signal on the last closed entry-bar, or None."""
    s = cfg.strategy
    r = cfg.risk

    ht_dir = _trend_direction(df_trend, s)
    if not ht_dir:
        return None

    detections: list[Detection] = []
    for name in s["detectors"]:
        if name == "user_patterns":
            for up in (user_patterns or []):
                d = eval_user(up, symbol, df_entry)
                if d.direction:
                    detections.append(d)
            continue
        fn = DETECTORS.get(name)
        if not fn:
            continue
        d = fn(df_entry, s)
        if d.direction:
            detections.append(d)

    if not detections:
        return None

    # Confluence: how many detectors agree with the HTF trend direction?
    agreeing = [d for d in detections if d.direction == ht_dir]
    if len(agreeing) < int(s["min_confluence"]):
        return None

    # News sentiment as tiebreaker / veto for weak setups
    if ht_dir == "long" and news_sentiment < -0.4:
        logger.debug(f"{symbol}: veto long — bearish news sentiment {news_sentiment}")
        return None
    if ht_dir == "short" and news_sentiment > 0.4:
        logger.debug(f"{symbol}: veto short — bullish news sentiment {news_sentiment}")
        return None

    # ATR-based SL / TP
    atr_series = ind.atr(df_entry, s["atr_period"])
    atr_now = float(atr_series.iloc[-1])
    if pd.isna(atr_now) or atr_now <= 0:
        return None
    entry = float(df_entry["close"].iloc[-1])
    if ht_dir == "long":
        sl = entry - atr_now * float(s["atr_sl_multiplier"])
        tp = entry + atr_now * float(s["atr_tp_multiplier"])
    else:
        sl = entry + atr_now * float(s["atr_sl_multiplier"])
        tp = entry - atr_now * float(s["atr_tp_multiplier"])

    risk_dist = abs(entry - sl)
    reward_dist = abs(tp - entry)
    if risk_dist <= 0:
        return None
    rr = reward_dist / risk_dist
    if rr < float(r["min_rr_ratio"]):
        logger.debug(f"{symbol}: R:R {rr:.2f} below minimum")
        return None

    confidence = min(1.0, sum(d.confidence for d in agreeing) / max(1, len(agreeing)))

    return Signal(
        time_utc=datetime.now(timezone.utc),
        symbol=symbol,
        direction=ht_dir,
        entry=entry,
        stop_loss=sl,
        take_profit=tp,
        rr=rr,
        confidence=confidence,
        reasons=[d.reason for d in agreeing if d.reason],
        detectors=[d.name for d in agreeing],
        news_sentiment=news_sentiment,
    )
