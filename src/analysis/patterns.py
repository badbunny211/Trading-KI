"""Pattern / setup detectors.

Each detector takes a bar dataframe (indexed by UTC datetime) plus a strategy
dict, and returns a ``Detection`` describing the direction and confidence
if the setup is present on the *last closed* bar. Detectors are pure
functions — no I/O, no state.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import pandas as pd

from . import indicators as ind


@dataclass
class Detection:
    name: str
    direction: str          # "long" | "short" | ""  (empty = no signal)
    confidence: float       # 0..1, subjective, used for tie-breaking
    reason: str = ""


NoSignal = Detection(name="", direction="", confidence=0.0)


# ---- 1. EMA-based trend follower ----------------------------------------
def trend_ema(df: pd.DataFrame, s: dict) -> Detection:
    if len(df) < s["ema_trend"] + 2:
        return NoSignal
    fast = ind.ema(df["close"], s["ema_fast"])
    slow = ind.ema(df["close"], s["ema_slow"])
    trend = ind.ema(df["close"], s["ema_trend"])

    close = df["close"].iloc[-1]
    if pd.isna(trend.iloc[-1]):
        return NoSignal

    # Trend structure: fast > slow > trend (bullish) or reverse (bearish)
    bull = fast.iloc[-1] > slow.iloc[-1] > trend.iloc[-1] and close > trend.iloc[-1]
    bear = fast.iloc[-1] < slow.iloc[-1] < trend.iloc[-1] and close < trend.iloc[-1]
    if bull:
        return Detection("trend_ema", "long", 0.6, "EMA stack bullish above EMA200")
    if bear:
        return Detection("trend_ema", "short", 0.6, "EMA stack bearish below EMA200")
    return NoSignal


# ---- 2. RSI reversal at extremes ----------------------------------------
def rsi_reversal(df: pd.DataFrame, s: dict) -> Detection:
    if len(df) < s["rsi_period"] + 3:
        return NoSignal
    r = ind.rsi(df["close"], s["rsi_period"])
    last, prev = r.iloc[-1], r.iloc[-2]
    if pd.isna(last) or pd.isna(prev):
        return NoSignal
    if prev < s["rsi_oversold"] <= last:
        return Detection("rsi_reversal", "long", 0.5,
                         f"RSI cross up from {prev:.1f} to {last:.1f}")
    if prev > s["rsi_overbought"] >= last:
        return Detection("rsi_reversal", "short", 0.5,
                         f"RSI cross down from {prev:.1f} to {last:.1f}")
    return NoSignal


# ---- 3. Break-and-retest of EMA200 or prior swing -----------------------
def break_and_retest(df: pd.DataFrame, s: dict) -> Detection:
    """Classic setup:

    * price crossed EMA200 several bars ago (break),
    * pulled back to touch it, then closed away again (retest hold).
    """
    if len(df) < s["ema_trend"] + 20:
        return NoSignal
    trend = ind.ema(df["close"], s["ema_trend"])
    if trend.iloc[-1] != trend.iloc[-1]:  # NaN
        return NoSignal
    recent = df.iloc[-10:]
    trend_recent = trend.iloc[-10:]

    close_now = df["close"].iloc[-1]
    trend_now = trend.iloc[-1]

    # Was there a bullish break in the last 10 bars?
    prior_below = (recent["close"] < trend_recent).iloc[:5].any()
    prior_break_up = (recent["close"] > trend_recent).iloc[:5].any() and prior_below
    touched = (recent["low"] <= trend_recent).iloc[-5:].any()
    holding_above = close_now > trend_now
    if prior_break_up and touched and holding_above:
        return Detection("break_and_retest", "long", 0.7,
                         "broke above EMA200, retested and holding")

    prior_above = (recent["close"] > trend_recent).iloc[:5].any()
    prior_break_dn = (recent["close"] < trend_recent).iloc[:5].any() and prior_above
    touched_dn = (recent["high"] >= trend_recent).iloc[-5:].any()
    holding_below = close_now < trend_now
    if prior_break_dn and touched_dn and holding_below:
        return Detection("break_and_retest", "short", 0.7,
                         "broke below EMA200, retested and holding")
    return NoSignal


DETECTORS: dict[str, Callable[[pd.DataFrame, dict], Detection]] = {
    "trend_ema": trend_ema,
    "rsi_reversal": rsi_reversal,
    "break_and_retest": break_and_retest,
}
