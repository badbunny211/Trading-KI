"""Chart Analyzer — regime detection + structured chart read.

Translates TradingView's pre-computed indicators (via ``TradingViewFeed``)
into the three regimes from the reference schematic:

    - "Stuck in Range"       → mean-revert between S/R
    - "Catching the Trend"   → pullback into 50-EMA in the trend direction
    - "Against the Grain"    → fade a completed swing (counter-trend)

Each regime carries a concrete entry idea, an ATR-based stop, and a target
computed from support / resistance so it can be fed directly into the
signal engine.

The output is deliberately declarative so the Pushover message and the
browser dashboard can render the same thing.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict, field
from typing import Any


REGIME_RANGE = "range"
REGIME_TREND = "trend"
REGIME_AGAINST_GRAIN = "against_grain"
REGIME_UNKNOWN = "unknown"


@dataclass
class ChartRead:
    """Structured chart read a human (or the notifier) can act on."""
    symbol: str
    regime: str
    direction: str                 # "long" | "short" | ""
    confidence: float              # 0..1
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    rr: float | None = None
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    tf_bias: dict[str, str] = field(default_factory=dict)
    macro_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def headline(self) -> str:
        if not self.direction:
            return f"{self.symbol}: {self.regime} — no actionable setup"
        arrow = "↑" if self.direction == "long" else "↓"
        return (
            f"{self.symbol} {arrow} {self.regime.replace('_', ' ').upper()} "
            f"@ {self.entry:.4f} SL {self.stop_loss:.4f} TP {self.take_profit:.4f} "
            f"(R:R {self.rr:.1f}, conf {self.confidence:.0%})"
        )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def analyze(snapshot, mtf, cfg, macro: dict[str, Any] | None = None) -> ChartRead:
    """Build a ChartRead from a TradingView snapshot + MTF context."""
    ind = snapshot.indicators or {}
    price = float(snapshot.price)
    regime = detect_regime(ind, cfg)
    macro = macro or {}
    macro_note = _macro_note(snapshot.symbol, macro)

    if regime == REGIME_TREND:
        read = _plan_trend(snapshot, ind, mtf, cfg)
    elif regime == REGIME_RANGE:
        read = _plan_range(snapshot, ind, cfg)
    elif regime == REGIME_AGAINST_GRAIN and cfg.strategy["regime"]["against_grain_ok"]:
        read = _plan_against_grain(snapshot, ind, mtf, cfg)
    else:
        read = ChartRead(
            symbol=snapshot.symbol, regime=regime, direction="", confidence=0.0,
            reasons=["regime not tradable under current config"],
        )

    read.tf_bias = mtf.bias_per_tf if mtf else {}
    read.macro_note = macro_note

    # SL-Cap + hartes R:R (default 4:1 aus config.risk.min_rr_ratio).
    apply_risk_shape(read, snapshot.symbol, cfg)

    # Composite score guard
    min_score = float(cfg.strategy.get("chart_analysis", {}).get("min_score", 0.6))
    if read.direction and read.confidence < min_score:
        read.warnings.append(
            f"confidence {read.confidence:.0%} below min {min_score:.0%}, downgrading"
        )
        read.direction = ""
    _ = price  # kept for future use (VWAP delta, etc.)
    return read


# ---------------------------------------------------------------------------
# SL/TP shaping — max_sl_pips cap + forced R:R
# ---------------------------------------------------------------------------
def pip_size_for(symbol: str) -> float:
    """Return the pip size for a symbol (mirrors execution.paper)."""
    sym = symbol.upper()
    if "JPY" in sym:
        return 0.01
    if sym == "XAUUSD":
        return 0.10
    if sym == "XAGUSD":
        return 0.01
    return 0.0001


def apply_risk_shape(read: "ChartRead", symbol: str, cfg) -> None:
    """Cap SL AND TP at their max-pips limit and enforce ``min_rr_ratio``.

    Beide Distanzen werden absolut gedeckelt (Standard 30 pips). Der
    ``target_rr_ratio`` (Default 4:1) wird nur so weit umgesetzt wie der
    TP-Cap es zulaesst. Faellt das resultierende R:R unter
    ``min_rr_ratio`` (Default 1.5), wird die Richtung geloescht — das
    Signal geht so nicht raus.

    Mutates ``read`` in place. Bei fehlendem Plan macht die Funktion nichts.
    """
    if not read.direction or read.entry is None or read.stop_loss is None:
        return
    pip = pip_size_for(symbol)
    risk_cfg = getattr(cfg, "risk", None) or {}

    # --- SL-Cap ---------------------------------------------------------
    sl_caps = (risk_cfg.get("max_sl_pips") or {})
    sl_cap_pips = float(sl_caps.get(symbol, sl_caps.get("default", 30)))
    max_sl_dist = sl_cap_pips * pip
    dist = abs(read.entry - read.stop_loss)
    if dist > max_sl_dist and max_sl_dist > 0:
        if read.direction == "long":
            read.stop_loss = read.entry - max_sl_dist
        else:
            read.stop_loss = read.entry + max_sl_dist
        read.warnings.append(
            f"SL capped at {sl_cap_pips:.0f} pips (was {dist/pip:.1f})"
        )
        dist = max_sl_dist

    if dist <= 0:
        return

    # --- Ziel-TP aus target_rr ------------------------------------------
    rr_target = float(risk_cfg.get("target_rr_ratio",
                                   risk_cfg.get("min_rr_ratio", 4.0)))
    if read.direction == "long":
        read.take_profit = read.entry + rr_target * dist
    else:
        read.take_profit = read.entry - rr_target * dist

    # --- TP-Cap ---------------------------------------------------------
    tp_caps = (risk_cfg.get("max_tp_pips") or {})
    tp_cap_pips = float(tp_caps.get(symbol, tp_caps.get("default", 30)))
    max_tp_dist = tp_cap_pips * pip
    tp_dist = abs(read.take_profit - read.entry)
    if tp_dist > max_tp_dist and max_tp_dist > 0:
        if read.direction == "long":
            read.take_profit = read.entry + max_tp_dist
        else:
            read.take_profit = read.entry - max_tp_dist
        read.warnings.append(
            f"TP capped at {tp_cap_pips:.0f} pips (was {tp_dist/pip:.1f})"
        )
        tp_dist = max_tp_dist

    # --- R:R nach Cap neu berechnen + min_rr-Guard ----------------------
    read.rr = tp_dist / max(1e-9, dist)
    min_rr = float(risk_cfg.get("min_rr_ratio", 1.5))
    if read.rr < min_rr:
        read.warnings.append(
            f"R:R {read.rr:.2f} < min {min_rr:.2f} after cap — signal skipped"
        )
        read.direction = ""      # signal verwerfen: build_tv_signal wird None


# ---------------------------------------------------------------------------
# Regime detection
# ---------------------------------------------------------------------------
def detect_regime(indicators: dict, cfg) -> str:
    adx = _safe_get(indicators, ("adx", "value"))
    bbw = _safe_get(indicators, ("bollinger_bands", "width"))
    trend_str = _safe_get(indicators, ("adx", "trend_strength")) or ""
    trend_label = _safe_get(indicators, ("market_structure_hint",)) or ""
    reg_cfg = cfg.strategy.get("regime", {}) or {}
    trend_th = float(reg_cfg.get("adx_trend_threshold", 22))
    range_th = float(reg_cfg.get("adx_range_threshold", 18))
    squeeze_th = float(reg_cfg.get("bbw_squeeze", 0.03))

    # 1) Trend regime
    if adx is not None and adx >= trend_th:
        return REGIME_TREND
    # Fallback: TV's own trend_strength verdict
    if "Strong" in trend_str:
        return REGIME_TREND
    # 2) Range regime — quiet ADX or tight bands
    if adx is not None and adx <= range_th:
        return REGIME_RANGE
    if bbw is not None and bbw <= squeeze_th:
        return REGIME_RANGE
    # 3) Otherwise treat as against-grain candidate (chop after impulse)
    if trend_label:
        return REGIME_AGAINST_GRAIN
    return REGIME_UNKNOWN


# ---------------------------------------------------------------------------
# Plan builders — one per regime
# ---------------------------------------------------------------------------
def _plan_trend(snapshot, indicators: dict, mtf, cfg) -> ChartRead:
    """Entry on pullback in the direction of the higher-timeframe trend.

    Mirrors the "Catching the Trend" panel: buy pullback into the 50-EMA
    when 4H/D bias is bullish, sell rally into the 50-EMA when bearish.
    """
    price = float(snapshot.price)
    ema50 = _safe_get(indicators, ("ema", "ema50"))
    ema200 = _safe_get(indicators, ("ema", "ema200"))
    atr = _safe_get(indicators, ("atr", "value"))
    rsi = _safe_get(indicators, ("rsi", "value"))
    ms = snapshot.market_structure or {}
    trend = (ms.get("trend") or "").lower()
    if trend not in ("bullish", "bearish"):
        trend = "bullish" if (mtf and mtf.trend == "bullish") else (
            "bearish" if (mtf and mtf.trend == "bearish") else ""
        )
    if not trend or not atr or atr <= 0:
        return ChartRead(snapshot.symbol, REGIME_TREND, "", 0.0,
                         reasons=["trend or ATR missing"])

    direction = "long" if trend == "bullish" else "short"
    sl_mult = float(cfg.strategy["atr_sl_multiplier"])
    tp_mult = float(cfg.strategy["atr_tp_multiplier"])
    if direction == "long":
        entry = price
        stop = entry - sl_mult * atr
        take = entry + tp_mult * atr
    else:
        entry = price
        stop = entry + sl_mult * atr
        take = entry - tp_mult * atr
    rr = abs(take - entry) / max(1e-9, abs(entry - stop))

    reasons = [f"trend={trend}"]
    if ema200 is not None:
        pos = "above" if price >= ema200 else "below"
        reasons.append(f"price {pos} EMA200 ({ema200:.4f})")
    if ema50 is not None:
        reasons.append(f"EMA50 pullback anchor at {ema50:.4f}")
    if rsi is not None:
        reasons.append(f"RSI {rsi:.1f}")
    if mtf and mtf.aligned:
        reasons.append(f"MTF aligned {mtf.trend}")

    conf = _confidence_trend(indicators, mtf, cfg)
    return ChartRead(
        symbol=snapshot.symbol, regime=REGIME_TREND, direction=direction,
        confidence=conf, entry=entry, stop_loss=stop, take_profit=take, rr=rr,
        reasons=reasons,
    )


def _plan_range(snapshot, indicators: dict, cfg) -> ChartRead:
    """Buy support / sell resistance inside a range."""
    price = float(snapshot.price)
    sr = indicators.get("support_resistance", {}) or {}
    support = sr.get("nearest_support")
    resistance = sr.get("nearest_resistance")
    atr = _safe_get(indicators, ("atr", "value")) or (price * 0.005)
    if support is None or resistance is None:
        return ChartRead(snapshot.symbol, REGIME_RANGE, "", 0.0,
                         reasons=["missing S/R levels"])
    band = resistance - support
    if band <= 0:
        return ChartRead(snapshot.symbol, REGIME_RANGE, "", 0.0,
                         reasons=["degenerate range"])
    depth = (price - support) / band  # 0 at support, 1 at resistance
    if depth <= 0.30:                 # near support → long
        direction = "long"
        entry = price
        stop = support - 0.5 * atr
        take = resistance
    elif depth >= 0.70:               # near resistance → short
        direction = "short"
        entry = price
        stop = resistance + 0.5 * atr
        take = support
    else:
        return ChartRead(snapshot.symbol, REGIME_RANGE, "", 0.0,
                         reasons=[f"mid-range (depth {depth:.2f}) — wait"])
    rr = abs(take - entry) / max(1e-9, abs(entry - stop))
    conf = _confidence_range(indicators, depth)
    reasons = [f"range S={support:.4f} R={resistance:.4f}",
               f"depth {depth:.2f} — {'near support' if depth < 0.5 else 'near resistance'}"]
    return ChartRead(
        symbol=snapshot.symbol, regime=REGIME_RANGE, direction=direction,
        confidence=conf, entry=entry, stop_loss=stop, take_profit=take, rr=rr,
        reasons=reasons,
    )


def _plan_against_grain(snapshot, indicators: dict, mtf, cfg) -> ChartRead:
    """Fade the trend — only fires when the RSI extreme and swing exhausted."""
    price = float(snapshot.price)
    rsi = _safe_get(indicators, ("rsi", "value"))
    atr = _safe_get(indicators, ("atr", "value"))
    if rsi is None or atr is None or atr <= 0:
        return ChartRead(snapshot.symbol, REGIME_AGAINST_GRAIN, "", 0.0,
                         reasons=["missing RSI/ATR"])
    over_bought = float(cfg.strategy["rsi_overbought"])
    over_sold = float(cfg.strategy["rsi_oversold"])
    direction = ""
    if rsi >= over_bought:
        direction = "short"
    elif rsi <= over_sold:
        direction = "long"
    else:
        return ChartRead(snapshot.symbol, REGIME_AGAINST_GRAIN, "", 0.0,
                         reasons=[f"RSI {rsi:.1f} not at extreme"])

    sl_mult = float(cfg.strategy["atr_sl_multiplier"])
    tp_mult = float(cfg.strategy["atr_tp_multiplier"])
    if direction == "long":
        stop = price - sl_mult * atr
        take = price + tp_mult * atr
    else:
        stop = price + sl_mult * atr
        take = price - tp_mult * atr
    rr = abs(take - price) / max(1e-9, abs(price - stop))
    conf = 0.45 if not (mtf and mtf.aligned) else 0.35   # never high
    reasons = [f"counter-trend RSI extreme {rsi:.1f}"]
    return ChartRead(
        symbol=snapshot.symbol, regime=REGIME_AGAINST_GRAIN, direction=direction,
        confidence=conf, entry=price, stop_loss=stop, take_profit=take, rr=rr,
        reasons=reasons,
        warnings=["against-grain trade — small size, tight stop"],
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _confidence_trend(indicators: dict, mtf, cfg) -> float:
    """Weighted composite score in [0, 1]."""
    weights = cfg.strategy.get("chart_analysis", {})
    w_trend = float(weights.get("weight_trend", 0.35))
    w_mom = float(weights.get("weight_momentum", 0.25))
    w_struct = float(weights.get("weight_structure", 0.20))
    w_mtf = float(weights.get("weight_mtf", 0.20))

    trend_pts = 0.0
    ema = indicators.get("ema", {}) or {}
    if ema.get("ema20") and ema.get("ema50") and ema.get("ema200"):
        if ema["ema20"] > ema["ema50"] > ema["ema200"]:
            trend_pts = 1.0
        elif ema["ema20"] > ema["ema50"]:
            trend_pts = 0.6
        elif ema["ema20"] < ema["ema50"] < ema["ema200"]:
            trend_pts = 1.0
        elif ema["ema20"] < ema["ema50"]:
            trend_pts = 0.6

    macd = indicators.get("macd", {}) or {}
    mom_pts = 0.5
    if macd.get("crossover") == "Bullish":
        mom_pts = 0.9
    elif macd.get("crossover") == "Bearish":
        mom_pts = 0.9  # symmetric — direction already picked by trend
    rsi = _safe_get(indicators, ("rsi", "value"))
    if rsi is not None:
        if 40 <= rsi <= 65:
            mom_pts = max(mom_pts, 0.75)
        elif rsi > 78 or rsi < 22:
            mom_pts = min(mom_pts, 0.4)  # extreme = over-extended

    adx = _safe_get(indicators, ("adx", "value")) or 0.0
    struct_pts = min(1.0, adx / 40.0)

    mtf_pts = 0.5
    if mtf and mtf.aligned:
        mtf_pts = 1.0
    elif mtf and mtf.trend == "mixed":
        mtf_pts = 0.4

    score = w_trend * trend_pts + w_mom * mom_pts + w_struct * struct_pts + w_mtf * mtf_pts
    return max(0.0, min(1.0, score))


def _confidence_range(indicators: dict, depth: float) -> float:
    """Simple range confidence — reward extremes, penalise mid-range."""
    edge = 1.0 - abs(depth - 0.5) * 2.0       # 1 at edges, 0 in the middle
    bbw = _safe_get(indicators, ("bollinger_bands", "width")) or 0.03
    tightness = max(0.0, min(1.0, 0.05 / max(1e-9, bbw)))  # tighter = better
    return max(0.0, min(1.0, 0.6 * edge + 0.4 * tightness))


def _macro_note(symbol: str, macro: dict) -> str:
    if not macro:
        return ""
    if not (symbol.endswith("USDT") or symbol.startswith("BTC") or symbol.startswith("ETH")):
        return ""
    btc = macro.get("bitcoin") or {}
    assessment = macro.get("assessment") or {}
    label = assessment.get("label") or "NEUTRAL"
    change = btc.get("change_24h_pct")
    if change is None:
        return f"BTC macro: {label}"
    return f"BTC macro: {label} ({change:+.2f}% 24h)"


def _safe_get(d: dict | None, path: tuple[str, ...]):
    cur: Any = d or {}
    for k in path:
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur
