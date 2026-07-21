"""Pure-pandas technical indicators.

We avoid pandas-ta for the basic ones to keep the codebase auditable and
independent of a fast-moving optional dependency. Add pandas-ta if you
need exotic indicators later.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False, min_periods=period).mean()


def sma(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(period, min_periods=period).mean()


def rsi(series: pd.Series, period: int = 14) -> pd.Series:
    delta = series.diff()
    up = delta.clip(lower=0.0)
    down = -delta.clip(upper=0.0)
    roll_up = up.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    roll_down = down.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = roll_up / roll_down.replace(0, np.nan)
    return 100 - (100 / (1 + rs))


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    high, low, close = df["high"], df["low"], df["close"]
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            (high - low).abs(),
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def macd(series: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9):
    macd_line = ema(series, fast) - ema(series, slow)
    sig_line = ema(macd_line, signal)
    hist = macd_line - sig_line
    return macd_line, sig_line, hist


def swing_points(series: pd.Series, window: int = 5) -> tuple[pd.Series, pd.Series]:
    """Return two boolean series: swing_highs, swing_lows.

    A bar is a swing high if its value is the max in a ``window``-sized
    two-sided window (and analogously for lows).
    """
    rolling_max = series.rolling(window * 2 + 1, center=True).max()
    rolling_min = series.rolling(window * 2 + 1, center=True).min()
    return series.eq(rolling_max), series.eq(rolling_min)
