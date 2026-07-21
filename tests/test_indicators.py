import numpy as np
import pandas as pd

from src.analysis import indicators as ind


def _fake_bars(n=300, seed=42):
    rng = np.random.default_rng(seed)
    close = 100 + rng.normal(0, 0.5, size=n).cumsum()
    high = close + np.abs(rng.normal(0, 0.2, size=n))
    low  = close - np.abs(rng.normal(0, 0.2, size=n))
    openp = np.r_[close[0], close[:-1]]
    idx = pd.date_range("2025-01-01", periods=n, freq="15min")
    return pd.DataFrame({"open": openp, "high": high, "low": low, "close": close},
                        index=idx)


def test_ema_stability():
    s = pd.Series(np.arange(1, 51, dtype=float))
    e = ind.ema(s, 10)
    assert not e.isna().tail(30).any()
    assert e.iloc[-1] > e.iloc[10]


def test_rsi_bounds():
    df = _fake_bars()
    r = ind.rsi(df["close"], 14).dropna()
    assert (r >= 0).all() and (r <= 100).all()


def test_atr_positive():
    df = _fake_bars()
    a = ind.atr(df, 14).dropna()
    assert (a > 0).all()


def test_swing_points():
    df = _fake_bars()
    hi, lo = ind.swing_points(df["close"], window=5)
    assert hi.sum() > 0 and lo.sum() > 0
