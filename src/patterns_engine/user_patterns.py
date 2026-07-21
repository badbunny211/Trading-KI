"""User-defined pattern engine.

When you send me a chart image, I translate it into a JSON pattern file
placed under ``patterns/``. Each file is a small rule set — conditions
that must ALL be true on the last closed bar for the pattern to fire.

Grammar (see patterns/README.md for full docs):

    {
      "name":        "gold_break_of_asia_high",
      "direction":   "long",          // long | short
      "confidence":  0.75,             // 0..1
      "timeframe":   "M15",            // must match cfg.timeframes.entry
      "symbols":     ["XAUUSD"],       // empty list = all watched symbols
      "conditions": [
        {"op": ">",  "left": {"src": "close"}, "right": {"src": "ema", "period": 200}},
        {"op": "<",  "left": {"src": "rsi", "period": 14}, "right": {"const": 70}},
        {"op": "crossed_up",
         "left":  {"src": "close"},
         "right": {"src": "rolling_high", "period": 20, "offset": 1}}
      ]
    }
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
from loguru import logger

from ..analysis import indicators as ind
from ..analysis.patterns import Detection


@dataclass
class UserPattern:
    name: str
    direction: str
    confidence: float
    timeframe: str
    symbols: list[str]
    conditions: list[dict]
    path: Path


def load_patterns(patterns_dir: Path | str) -> list[UserPattern]:
    patterns_dir = Path(patterns_dir)
    if not patterns_dir.exists():
        logger.info(f"no user patterns dir at {patterns_dir}")
        return []
    out: list[UserPattern] = []
    for f in sorted(patterns_dir.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            out.append(UserPattern(
                name=data["name"],
                direction=data["direction"],
                confidence=float(data.get("confidence", 0.5)),
                timeframe=data.get("timeframe", "M15"),
                symbols=list(data.get("symbols", [])),
                conditions=list(data["conditions"]),
                path=f,
            ))
        except (KeyError, ValueError, json.JSONDecodeError) as e:
            logger.warning(f"pattern {f.name} failed to load: {e}")
    logger.info(f"loaded {len(out)} user pattern(s)")
    return out


# ------------------------------------------------------------------
#  Rule DSL evaluation
# ------------------------------------------------------------------
_ALLOWED_OPS = {">", "<", ">=", "<=", "==", "!=", "crossed_up", "crossed_down"}


def _resolve(expr: dict, df: pd.DataFrame) -> pd.Series | float:
    """Resolve a token in a condition into a pandas Series (or scalar)."""
    if "const" in expr:
        return float(expr["const"])

    src = expr.get("src")
    period = int(expr.get("period", 0))
    offset = int(expr.get("offset", 0))    # positive = look further back

    if src == "close":
        s = df["close"]
    elif src == "open":
        s = df["open"]
    elif src == "high":
        s = df["high"]
    elif src == "low":
        s = df["low"]
    elif src == "ema":
        s = ind.ema(df["close"], period)
    elif src == "sma":
        s = ind.sma(df["close"], period)
    elif src == "rsi":
        s = ind.rsi(df["close"], period or 14)
    elif src == "atr":
        s = ind.atr(df, period or 14)
    elif src == "rolling_high":
        s = df["high"].rolling(period, min_periods=period).max()
    elif src == "rolling_low":
        s = df["low"].rolling(period, min_periods=period).min()
    else:
        raise ValueError(f"unknown src in pattern: {src!r}")

    if offset:
        s = s.shift(offset)
    return s


def _eval_condition(cond: dict, df: pd.DataFrame) -> bool:
    op = cond["op"]
    if op not in _ALLOWED_OPS:
        raise ValueError(f"unsupported op {op!r}")

    left = _resolve(cond["left"], df)
    right = _resolve(cond["right"], df)

    def last(v):
        return v.iloc[-1] if isinstance(v, pd.Series) else v

    def prev(v):
        return v.iloc[-2] if isinstance(v, pd.Series) else v

    lv, rv = last(left), last(right)
    if pd.isna(lv) or pd.isna(rv):
        return False

    if op == ">":  return lv > rv
    if op == "<":  return lv < rv
    if op == ">=": return lv >= rv
    if op == "<=": return lv <= rv
    if op == "==": return lv == rv
    if op == "!=": return lv != rv

    lv_prev, rv_prev = prev(left), prev(right)
    if pd.isna(lv_prev) or pd.isna(rv_prev):
        return False
    if op == "crossed_up":
        return lv_prev <= rv_prev and lv > rv
    if op == "crossed_down":
        return lv_prev >= rv_prev and lv < rv
    return False


def evaluate(pattern: UserPattern, symbol: str, df: pd.DataFrame) -> Detection:
    if pattern.symbols and symbol not in pattern.symbols:
        return Detection("", "", 0.0)
    try:
        ok = all(_eval_condition(c, df) for c in pattern.conditions)
    except Exception as e:
        logger.warning(f"pattern {pattern.name} eval error: {e}")
        return Detection("", "", 0.0)
    if not ok:
        return Detection("", "", 0.0)
    return Detection(
        name=f"user:{pattern.name}",
        direction=pattern.direction,
        confidence=pattern.confidence,
        reason=f"user pattern {pattern.name} matched",
    )
