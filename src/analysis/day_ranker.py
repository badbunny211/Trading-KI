"""Day-Ranker — welche Paare heute traden.

Bewertet jedes konfigurierte Symbol multi-faktoriell und liefert eine
Rangliste mit Grade (A/B/C/D). Der beste Vorschlag ist der "Top Pick"
des Tages, den das Dashboard prominent zeigt.

Faktoren (jeweils 0..1):

- ``regime_clarity``     Wie eindeutig ist das Regime? (Trend > Range > ...)
- ``chart_confidence``   Konfidenz aus dem Chart-Analyzer
- ``mtf_alignment``      Wie stark stimmen W/D/4H/1H/15m überein?
- ``rr_quality``         R:R-Verhältnis normalisiert (1.5 → 0, 3.0 → 1.0)
- ``session_boost``      In London/NY-Overlap = 1.0, sonst 0.4
- ``spread_health``      Wie günstig ist der aktuelle Spread vs. Cap?
- ``volatility_health``  ATR% in gesundem Fenster? (1.0–3.0 % ideal)

Composite = gewichtete Summe. Grade-Schwellen: A ≥ 0.80, B ≥ 0.65,
C ≥ 0.50, sonst D.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict, field
from datetime import datetime, timezone
from typing import Any


DEFAULT_WEIGHTS = {
    "regime_clarity":    0.15,
    "chart_confidence":  0.25,
    "mtf_alignment":     0.20,
    "rr_quality":        0.10,
    "session_boost":     0.10,
    "spread_health":     0.10,
    "volatility_health": 0.10,
}


@dataclass
class Ranked:
    symbol: str
    grade: str                       # "A" | "B" | "C" | "D"
    score: float                     # 0..1
    direction: str                   # "long" | "short" | ""
    regime: str
    reasons: list[str] = field(default_factory=list)
    factors: dict[str, float] = field(default_factory=dict)
    # Passthrough of the underlying trade idea, for the dashboard.
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    rr: float | None = None
    confidence: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clarity_for_regime(regime: str, adx: float | None, bbw: float | None) -> tuple[float, str]:
    """Regime clarity 0..1 + human reason."""
    if regime == "trend":
        if adx is None:
            return 0.6, "trend, ADX unknown"
        c = min(1.0, max(0.0, (adx - 20) / 20.0))
        return c, f"trend, ADX {adx:.0f}"
    if regime == "range":
        if bbw is None:
            return 0.5, "range, BBW unknown"
        c = min(1.0, max(0.0, (0.06 - bbw) / 0.05))
        return c, f"range, BBW {bbw:.3f}"
    if regime == "against_grain":
        return 0.35, "counter-trend — small size"
    return 0.15, f"regime {regime}"


def _mtf_alignment_score(bias_per_tf: dict[str, str], direction: str) -> tuple[float, str]:
    if not bias_per_tf:
        return 0.5, "MTF unknown"
    label = "bullish" if direction == "long" else "bearish" if direction == "short" else ""
    if not label:
        return 0.5, "no direction"
    total = len(bias_per_tf)
    aligned = sum(1 for b in bias_per_tf.values() if b == label)
    against = sum(1 for b in bias_per_tf.values() if b and b != label and b != "neutral")
    score = max(0.0, (aligned - 0.5 * against) / max(1, total))
    return min(1.0, score), f"MTF {aligned}/{total} aligned"


def _rr_score(rr: float | None) -> tuple[float, str]:
    if not rr:
        return 0.0, "no plan"
    if rr < 1.5:
        return 0.0, f"R:R {rr:.1f} < 1.5"
    if rr >= 3.0:
        return 1.0, f"R:R {rr:.1f} — excellent"
    return (rr - 1.5) / 1.5, f"R:R {rr:.1f}"


def _spread_health(symbol: str, spread_pct: float | None, cfg) -> tuple[float, str]:
    if spread_pct is None:
        return 0.7, "spread unknown"
    caps = (cfg.risk.get("max_spread_pct") or {})
    cap = float(caps.get(symbol, caps.get("default", 0.05)))
    if cap <= 0:
        return 0.7, "no spread cap"
    usage = spread_pct / cap
    if usage >= 1.0:
        return 0.0, f"spread {spread_pct:.3f}% ≥ cap"
    return max(0.0, 1.0 - usage), f"spread {spread_pct:.3f}% ({usage*100:.0f}% of cap)"


def _vol_health(atr_pct: float | None) -> tuple[float, str]:
    """ATR% healthy in [1, 3] %, drops off outside."""
    if atr_pct is None:
        return 0.6, "ATR unknown"
    if atr_pct < 0.3:
        return 0.1, f"ATR {atr_pct:.2f}% — market too flat"
    if atr_pct <= 1.0:
        return atr_pct, f"ATR {atr_pct:.2f}% — slow"
    if atr_pct <= 3.0:
        return 1.0, f"ATR {atr_pct:.2f}% — healthy"
    if atr_pct <= 6.0:
        return max(0.2, 1.0 - (atr_pct - 3.0) / 3.0), f"ATR {atr_pct:.2f}% — volatile"
    return 0.15, f"ATR {atr_pct:.2f}% — extreme"


def _session_boost(session_open: bool, session_name: str | None) -> tuple[float, str]:
    if session_open:
        return 1.0, f"session {session_name or 'open'}"
    return 0.4, "session closed"


def _grade(score: float) -> str:
    if score >= 0.80: return "A"
    if score >= 0.65: return "B"
    if score >= 0.50: return "C"
    return "D"


def rank_symbol(
    symbol: str,
    *,
    snapshot,
    mtf,
    read,
    cfg,
    spread_pct: float | None = None,
    session_open: bool = True,
    session_name: str | None = None,
    weights: dict[str, float] | None = None,
) -> Ranked:
    """Return a ``Ranked`` for a single symbol."""
    weights = weights or DEFAULT_WEIGHTS
    ind = snapshot.indicators or {}
    atr_pct = None
    atr_block = ind.get("atr") if isinstance(ind, dict) else None
    if isinstance(atr_block, dict):
        atr_pct = atr_block.get("percent_of_price")

    adx = None
    adx_block = ind.get("adx") if isinstance(ind, dict) else None
    if isinstance(adx_block, dict):
        adx = adx_block.get("value")
    bbw = None
    bb = ind.get("bollinger_bands") if isinstance(ind, dict) else None
    if isinstance(bb, dict):
        bbw = bb.get("width")

    f_clarity, r_clarity = _clarity_for_regime(read.regime, adx, bbw)
    f_mtf, r_mtf = _mtf_alignment_score(getattr(mtf, "bias_per_tf", {}) or {}, read.direction)
    f_rr, r_rr = _rr_score(read.rr)
    f_spread, r_spread = _spread_health(symbol, spread_pct, cfg)
    f_vol, r_vol = _vol_health(atr_pct)
    f_session, r_session = _session_boost(session_open, session_name)

    factors = {
        "regime_clarity":    round(f_clarity, 3),
        "chart_confidence":  round(float(read.confidence or 0.0), 3),
        "mtf_alignment":     round(f_mtf, 3),
        "rr_quality":        round(f_rr, 3),
        "session_boost":     round(f_session, 3),
        "spread_health":     round(f_spread, 3),
        "volatility_health": round(f_vol, 3),
    }
    score = sum(factors[k] * float(weights.get(k, 0.0)) for k in factors)
    # Hard veto: no direction OR R:R below minimum → cap at 0.25
    if not read.direction or not read.rr or read.rr < float(cfg.risk.get("min_rr_ratio", 1.5)):
        score = min(score, 0.25)

    reasons = [r for r in (r_clarity, r_mtf, r_rr, r_spread, r_vol, r_session) if r]

    return Ranked(
        symbol=symbol,
        grade=_grade(score),
        score=round(score, 3),
        direction=read.direction,
        regime=read.regime,
        reasons=reasons,
        factors=factors,
        entry=read.entry,
        stop_loss=read.stop_loss,
        take_profit=read.take_profit,
        rr=read.rr,
        confidence=round(float(read.confidence or 0.0), 3),
    )


def rank_all(items: list[Ranked]) -> list[Ranked]:
    """Sort a list of Ranked descending by score."""
    return sorted(items, key=lambda r: r.score, reverse=True)


def top_pick(items: list[Ranked]) -> Ranked | None:
    """Best A/B pick that actually has a direction, else None."""
    for r in rank_all(items):
        if r.direction and r.grade in ("A", "B"):
            return r
    return None


def build_summary(items: list[Ranked]) -> dict[str, Any]:
    """Compact summary for the dashboard."""
    ranked = rank_all(items)
    tp = top_pick(items)
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "top_pick": tp.to_dict() if tp else None,
        "ranked": [r.to_dict() for r in ranked],
    }
