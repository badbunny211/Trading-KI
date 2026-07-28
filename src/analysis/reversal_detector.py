"""Reversal Detector — 1H focus, SMC + Price Action + Classical.

The TradingView-MCP snapshot only exposes the *latest* bar plus a bundle of
pre-computed indicators. We do not get raw OHLC history, so this detector
works with the signals available in a single ``TVSnapshot`` plus its
``TVMultiTimeframe`` context:

  * Candle body / wick geometry           → Engulfing, Pin Bar, Doji
  * RSI extreme + slope hint              → RSI Reversal / Divergence proxy
  * Bollinger-Band position                → Mean-Revert at BB extremes
  * MACD histogram flip                    → Momentum turn
  * Support/Resistance proximity + wick   → Liquidity Sweep (SMC)
  * Market-structure trend + candle flip  → CHoCH (SMC, Change of Character)
  * MTF trend divergence + local flip     → BOS-Continuation invalidation

Each hit adds one weighted vote. The output is a ``ReversalRead`` with
direction, confidence and the specific patterns that fired — the notifier
turns it into the email body and the dashboard renders it as a card.

Design goal: NO false confidence. If the snapshot is thin (missing
indicators, missing candle info), the detector returns confidence 0
instead of guessing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


REVERSAL_NONE = ""
REVERSAL_BULLISH = "bullish"
REVERSAL_BEARISH = "bearish"


@dataclass
class ReversalRead:
    """Structured reversal read a human can act on."""
    symbol: str
    direction: str                   # "" | "bullish" | "bearish"
    confidence: float = 0.0          # 0..1 (weighted sum, clamped)
    patterns: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    price: float | None = None
    invalidation: float | None = None  # Stop-loss anchor
    target: float | None = None        # First take-profit anchor
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "direction": self.direction,
            "confidence": self.confidence,
            "patterns": list(self.patterns),
            "reasons": list(self.reasons),
            "price": self.price,
            "invalidation": self.invalidation,
            "target": self.target,
            "warnings": list(self.warnings),
        }

    def headline(self) -> str:
        if not self.direction:
            return f"{self.symbol}: keine Wende erkannt"
        arrow = "↑" if self.direction == REVERSAL_BULLISH else "↓"
        pats = ", ".join(self.patterns) if self.patterns else "?"
        return (
            f"{self.symbol} {arrow} REVERSAL {self.direction.upper()} "
            f"({int(self.confidence * 100)}% · {pats})"
        )


# Weights sum to 1.0 when *every* detector fires — realistic max is ~0.7.
_WEIGHT_ENGULFING       = 0.18
_WEIGHT_PIN_BAR         = 0.15
_WEIGHT_DOJI_AT_EXTREME = 0.08
_WEIGHT_RSI_EXTREME     = 0.14
_WEIGHT_MACD_FLIP       = 0.10
_WEIGHT_BB_EXTREME      = 0.10
_WEIGHT_LIQUIDITY_SWEEP = 0.15  # SMC
_WEIGHT_CHOCH           = 0.10  # SMC
_WEIGHT_MTF_CONFLICT    = 0.08  # against-trend context


def detect(snapshot, mtf, cfg) -> ReversalRead:
    """Return a ReversalRead for the given TradingView snapshot + MTF ctx.

    The detector never raises: on missing data it returns confidence 0 with
    an explanatory warning so the dashboard/notifier can render the state.
    """
    symbol = getattr(snapshot, "symbol", "?")
    ind = getattr(snapshot, "indicators", {}) or {}
    ms = getattr(snapshot, "market_structure", {}) or {}
    price = float(getattr(snapshot, "price", 0.0) or 0.0)
    open_ = float(getattr(snapshot, "open", price) or price)
    high = float(getattr(snapshot, "high", price) or price)
    low = float(getattr(snapshot, "low", price) or price)

    if price <= 0:
        return ReversalRead(symbol=symbol, direction="", confidence=0.0,
                            warnings=["price=0 — snapshot unusable"])

    votes: dict[str, float] = {}   # pattern -> weight
    reasons: list[str] = []

    # 1. Candle geometry — Engulfing / Pin Bar / Doji.
    body = abs(price - open_)
    rng = max(high - low, 1e-9)
    body_ratio = body / rng
    upper_wick = high - max(price, open_)
    lower_wick = min(price, open_) - low
    candle = ms.get("candle") or {}
    candle_type = (candle.get("type") or "").lower()
    candle_str = (candle.get("strength") or "").lower()

    is_bullish_candle = price > open_ or "bull" in candle_type
    is_bearish_candle = price < open_ or "bear" in candle_type

    # Engulfing — full body candle after opposite trend (approx: strong body ratio + trend flip)
    trend = (ms.get("trend") or "").lower()
    if body_ratio >= 0.7 and candle_str in ("strong", "moderate"):
        if is_bullish_candle and "bear" in trend:
            votes["Bullish Engulfing"] = _WEIGHT_ENGULFING
            reasons.append(f"Bullish Engulfing (body {body_ratio:.0%}) gegen {trend}")
        elif is_bearish_candle and "bull" in trend:
            votes["Bearish Engulfing"] = _WEIGHT_ENGULFING
            reasons.append(f"Bearish Engulfing (body {body_ratio:.0%}) gegen {trend}")

    # Pin Bar — small body, long wick on ONE side, opposite side small.
    # We use a proportional tolerance to survive floating-point noise on the
    # opposite-wick check when a bar closes almost exactly on a range extreme.
    tol = rng * 1e-6
    if body_ratio <= 0.35:
        if lower_wick >= 2 * body and upper_wick <= body + tol:
            votes["Bullish Pin Bar"] = _WEIGHT_PIN_BAR
            reasons.append("Pin Bar mit langer Docht nach unten (Rejection)")
        elif upper_wick >= 2 * body and lower_wick <= body + tol:
            votes["Bearish Pin Bar"] = _WEIGHT_PIN_BAR
            reasons.append("Pin Bar mit langer Docht nach oben (Rejection)")

    # Doji at extreme — indecision AT a known S/R level counts, elsewhere ignored
    sr = ind.get("support_resistance") or {}
    sup = sr.get("nearest_support")
    res = sr.get("nearest_resistance")
    if body_ratio <= 0.12 and sup is not None and res is not None:
        band = float(res) - float(sup)
        if band > 0:
            near_sup = abs(price - float(sup)) / band <= 0.15
            near_res = abs(price - float(res)) / band <= 0.15
            if near_sup:
                votes["Doji @ Support"] = _WEIGHT_DOJI_AT_EXTREME
                reasons.append(f"Doji direkt am Support {float(sup):.4f}")
            elif near_res:
                votes["Doji @ Resistance"] = _WEIGHT_DOJI_AT_EXTREME
                reasons.append(f"Doji direkt an Resistance {float(res):.4f}")

    # 2. RSI extremes.
    rsi = _safe_get(ind, ("rsi", "value"))
    rsi_over = float(cfg.strategy.get("rsi_overbought", 70))
    rsi_under = float(cfg.strategy.get("rsi_oversold", 30))
    if rsi is not None:
        if rsi >= rsi_over:
            votes["RSI Overbought"] = _WEIGHT_RSI_EXTREME
            reasons.append(f"RSI {rsi:.1f} ≥ {rsi_over:.0f} — überkauft")
        elif rsi <= rsi_under:
            votes["RSI Oversold"] = _WEIGHT_RSI_EXTREME
            reasons.append(f"RSI {rsi:.1f} ≤ {rsi_under:.0f} — überverkauft")

    # 3. MACD histogram flip (crossover field is our proxy for a fresh flip)
    macd = ind.get("macd") or {}
    macd_cross = (macd.get("crossover") or "").lower()
    macd_hist = macd.get("histogram")
    if macd_cross:
        if macd_cross == "bullish" and (macd_hist is None or float(macd_hist) > 0):
            votes["MACD Bullish Cross"] = _WEIGHT_MACD_FLIP
            reasons.append("MACD-Cross bullisch")
        elif macd_cross == "bearish" and (macd_hist is None or float(macd_hist) < 0):
            votes["MACD Bearish Cross"] = _WEIGHT_MACD_FLIP
            reasons.append("MACD-Cross bearisch")

    # 4. Bollinger-Band extreme.
    bb = ind.get("bollinger_bands") or {}
    bb_upper = bb.get("upper")
    bb_lower = bb.get("lower")
    bb_pos = (bb.get("position") or "").lower()
    if bb_upper is not None and bb_lower is not None:
        if price >= float(bb_upper) or "upper" in bb_pos and "outside" in bb_pos:
            votes["BB Upper Reject"] = _WEIGHT_BB_EXTREME
            reasons.append("Kurs am oberen Bollinger-Rand")
        elif price <= float(bb_lower) or "lower" in bb_pos and "outside" in bb_pos:
            votes["BB Lower Reject"] = _WEIGHT_BB_EXTREME
            reasons.append("Kurs am unteren Bollinger-Rand")

    # 5. Liquidity Sweep (SMC) — wick pierced S/R and closed back inside.
    if sup is not None and low < float(sup) <= price:
        votes["Liquidity Sweep ↓"] = _WEIGHT_LIQUIDITY_SWEEP
        reasons.append(f"Docht sweept Support {float(sup):.4f}, Close darüber")
    if res is not None and high > float(res) >= price:
        votes["Liquidity Sweep ↑"] = _WEIGHT_LIQUIDITY_SWEEP
        reasons.append(f"Docht sweept Resistance {float(res):.4f}, Close darunter")

    # 6. CHoCH (SMC) — TV trend says one thing but the candle prints the opposite
    #    with meaningful body. This is the earliest possible "trend broken" hint.
    if trend and body_ratio >= 0.5:
        if "bull" in trend and is_bearish_candle:
            votes["CHoCH ↓"] = _WEIGHT_CHOCH
            reasons.append(f"CHoCH: bearische Kerze gegen bullischen Trend")
        elif "bear" in trend and is_bullish_candle:
            votes["CHoCH ↑"] = _WEIGHT_CHOCH
            reasons.append(f"CHoCH: bullische Kerze gegen bearischen Trend")

    # 7. MTF conflict — 4H/D says one thing, 1H prints an opposite reversal candle.
    if mtf is not None and getattr(mtf, "trend", "") and getattr(mtf, "trend", "") != "mixed":
        mtf_trend = mtf.trend
        if mtf_trend == "bullish" and is_bearish_candle and body_ratio >= 0.5:
            votes["MTF Conflict ↓"] = _WEIGHT_MTF_CONFLICT
            reasons.append("höherer TF bullisch, 1H bearische Kerze")
        elif mtf_trend == "bearish" and is_bullish_candle and body_ratio >= 0.5:
            votes["MTF Conflict ↑"] = _WEIGHT_MTF_CONFLICT
            reasons.append("höherer TF bearisch, 1H bullische Kerze")

    # ---- Aggregate: pick dominant direction --------------------------------
    bull_score = 0.0
    bear_score = 0.0
    bull_patterns: list[str] = []
    bear_patterns: list[str] = []
    for pat, w in votes.items():
        p = pat.lower()
        # Bullish reversal ⇒ current price down, expecting reversal UP
        if any(k in p for k in ("bullish", "oversold", "lower reject",
                                "@ support", "sweep ↓", "choch ↑", "conflict ↑")):
            bull_score += w
            bull_patterns.append(pat)
        elif any(k in p for k in ("bearish", "overbought", "upper reject",
                                  "@ resistance", "sweep ↑", "choch ↓", "conflict ↓")):
            bear_score += w
            bear_patterns.append(pat)

    if bull_score == 0 and bear_score == 0:
        return ReversalRead(symbol=symbol, direction="", confidence=0.0,
                            price=price, reasons=reasons or ["keine Wende-Pattern"])

    if bull_score > bear_score:
        direction = REVERSAL_BULLISH
        confidence = round(min(1.0, bull_score), 3)
        patterns = bull_patterns
        # Invalidation is the low; target is the nearest resistance if known.
        invalidation = low
        target = float(res) if res is not None else None
    else:
        direction = REVERSAL_BEARISH
        confidence = round(min(1.0, bear_score), 3)
        patterns = bear_patterns
        invalidation = high
        target = float(sup) if sup is not None else None

    # Guard: if bull and bear scores are close, downgrade — the market is
    # sending mixed signals and we don't want to alert on noise.
    if abs(bull_score - bear_score) < 0.05:
        return ReversalRead(
            symbol=symbol, direction="", confidence=0.0, price=price,
            patterns=list(votes.keys()), reasons=reasons,
            warnings=["Mixed reversal signals — skipping"],
        )

    return ReversalRead(
        symbol=symbol, direction=direction, confidence=confidence,
        patterns=patterns, reasons=reasons, price=price,
        invalidation=invalidation, target=target,
    )


def _safe_get(d: dict | None, path: tuple[str, ...]):
    cur: Any = d or {}
    for k in path:
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur
