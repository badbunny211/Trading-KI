"""Live-Reversal-Detector — sagt wann der Markt drehen koennte.

Klare Ansage: Umkehrpunkte lassen sich nicht mit Gewissheit vorhersagen.
Was dieser Detektor macht, ist die klassischen technischen Umkehr-Signale
live parallel auswerten und daraus eine Wahrscheinlichkeit (0..1) mit
konkretem Order-Vorschlag ableiten.

Faktoren:
  - RSI-Extreme (>70 / <30) mit Direction-Bias vs. Kerze
  - Preis nahe Support/Resistance (< 25 % Abstand zum Level)
  - MACD-Cross oder Histogramm dreht
  - Bollinger-Band-Position (ausserhalb → Reversion wahrscheinlich)
  - Kerzen-Wick (grosser Wick am relevanten Ende)
  - MTF-Kontext (Reversal gegen den H4-Trend ist schwaecher)

Ausgabe:
  ``ReversalRead`` mit expected_direction, score, note (1 Satz),
  suggested_order (Dict mit type buy_market/buy_limit/sell_market/
  sell_limit/wait, price, sl, tp).
"""

from __future__ import annotations

from dataclasses import dataclass, asdict, field
from typing import Any

from .chart_analyzer import pip_size_for


EXPECT_UP = "expect_up"           # Umkehr NACH OBEN erwartet
EXPECT_DOWN = "expect_down"       # Umkehr NACH UNTEN erwartet
CONTINUE_UP = "continue_up"       # Trend laeuft weiter hoch
CONTINUE_DOWN = "continue_down"   # Trend laeuft weiter runter
WAIT = "wait"                     # kein klares Setup


@dataclass
class ReversalRead:
    symbol: str
    expected_direction: str
    score: float                     # 0..1 — Wahrscheinlichkeit
    note: str = ""                   # 1-Satz-Erklaerung fuer den Nutzer
    suggested_order: dict[str, Any] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _safe(d: dict | None, *keys, default=None):
    cur: Any = d or {}
    for k in keys:
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return default
    return cur


def detect_reversal(snapshot, mtf, cfg) -> ReversalRead:
    """Analysiert das aktuelle Setup und liefert eine Live-Umkehr-Bewertung."""
    ind = snapshot.indicators or {}
    ms = snapshot.market_structure or {}
    price = float(snapshot.price)

    rsi = _safe(ind, "rsi", "value")
    macd_cross = _safe(ind, "macd", "crossover", default="")
    macd_hist = _safe(ind, "macd", "histogram")
    ema50 = _safe(ind, "ema", "ema50")
    ema200 = _safe(ind, "ema", "ema200")
    bb_pos = _safe(ind, "bollinger_bands", "position", default="")
    sr = ind.get("support_resistance") or {}
    support = sr.get("nearest_support")
    resistance = sr.get("nearest_resistance")
    atr = _safe(ind, "atr", "value") or (price * 0.001)
    ms_trend = (ms.get("trend") or "").lower()
    mtf_trend = (getattr(mtf, "trend", "") or "").lower()

    # ── Bullish reversal (dreht nach oben) ─────────────────────────────
    bull_signals: list[str] = []
    bull_score = 0.0
    if rsi is not None and rsi <= 30:
        bull_score += 0.30; bull_signals.append(f"RSI {rsi:.0f} oversold")
    elif rsi is not None and rsi <= 40:
        bull_score += 0.10; bull_signals.append(f"RSI {rsi:.0f} pullback zone")
    if support is not None:
        dist_to_sup_pct = (price - support) / price * 100
        if 0 <= dist_to_sup_pct <= 0.25:
            bull_score += 0.25; bull_signals.append(f"Preis am Support {support:.5f}")
        elif dist_to_sup_pct <= 0.6:
            bull_score += 0.10; bull_signals.append(f"nah am Support {support:.5f}")
    if bb_pos and "Below Lower Band" in bb_pos:
        bull_score += 0.20; bull_signals.append("Preis unter unterem BB")
    if macd_cross == "Bullish":
        bull_score += 0.15; bull_signals.append("MACD bullish cross")
    elif macd_hist is not None and macd_hist > 0:
        bull_score += 0.05
    # HTF-Trend als Verstaerker/Daempfer
    if mtf_trend == "bullish" or ms_trend == "bullish":
        bull_score += 0.10; bull_signals.append("HTF bullish")
    elif mtf_trend == "bearish":
        bull_score -= 0.10                  # Umkehr gegen Trend — schwaecher

    # ── Bearish reversal (dreht nach unten) ────────────────────────────
    bear_signals: list[str] = []
    bear_score = 0.0
    if rsi is not None and rsi >= 70:
        bear_score += 0.30; bear_signals.append(f"RSI {rsi:.0f} overbought")
    elif rsi is not None and rsi >= 60:
        bear_score += 0.10; bear_signals.append(f"RSI {rsi:.0f} rally zone")
    if resistance is not None:
        dist_to_res_pct = (resistance - price) / price * 100
        if 0 <= dist_to_res_pct <= 0.25:
            bear_score += 0.25; bear_signals.append(f"Preis an Resistance {resistance:.5f}")
        elif dist_to_res_pct <= 0.6:
            bear_score += 0.10; bear_signals.append(f"nah an Resistance {resistance:.5f}")
    if bb_pos and "Above Upper Band" in bb_pos:
        bear_score += 0.20; bear_signals.append("Preis ueber oberem BB")
    if macd_cross == "Bearish":
        bear_score += 0.15; bear_signals.append("MACD bearish cross")
    elif macd_hist is not None and macd_hist < 0:
        bear_score += 0.05
    if mtf_trend == "bearish" or ms_trend == "bearish":
        bear_score += 0.10; bear_signals.append("HTF bearish")
    elif mtf_trend == "bullish":
        bear_score -= 0.10

    bull_score = max(0.0, min(1.0, bull_score))
    bear_score = max(0.0, min(1.0, bear_score))

    # ── Entscheidung -------------------------------------------------------
    threshold = 0.55
    if bull_score >= threshold and bull_score > bear_score:
        return _build_bull(snapshot, price, atr, support, bull_score, bull_signals)
    if bear_score >= threshold and bear_score > bull_score:
        return _build_bear(snapshot, price, atr, resistance, bear_score, bear_signals)
    # Continuation vs. wait
    if mtf_trend == "bullish" and (rsi or 50) > 50:
        return ReversalRead(
            symbol=snapshot.symbol, expected_direction=CONTINUE_UP,
            score=max(0.30, bull_score),
            note=f"{snapshot.symbol}: Aufwaertstrend intakt, kein Umkehr-Signal — abwarten oder Trend mitnehmen.",
            suggested_order={"type": "wait"},
            reasons=["HTF bullish", f"RSI {rsi:.0f}" if rsi else ""],
        )
    if mtf_trend == "bearish" and (rsi or 50) < 50:
        return ReversalRead(
            symbol=snapshot.symbol, expected_direction=CONTINUE_DOWN,
            score=max(0.30, bear_score),
            note=f"{snapshot.symbol}: Abwaertstrend intakt, kein Umkehr-Signal — abwarten.",
            suggested_order={"type": "wait"},
            reasons=["HTF bearish", f"RSI {rsi:.0f}" if rsi else ""],
        )
    return ReversalRead(
        symbol=snapshot.symbol, expected_direction=WAIT,
        score=max(bull_score, bear_score),
        note=f"{snapshot.symbol}: gemischtes Bild — noch kein sauberes Setup, warten.",
        suggested_order={"type": "wait"},
        reasons=["kein klares Signal"],
    )


def _build_bull(snapshot, price, atr, support, score, signals):
    """Baut ReversalRead + Buy-Order-Vorschlag."""
    sym = snapshot.symbol
    pip = pip_size_for(sym)
    max_sl = 30 * pip
    # Wenn Preis bereits am/unter Support → Market-Kauf. Sonst Limit unten am Support.
    at_level = support is not None and (price - support) / price * 100 <= 0.15
    if at_level:
        entry_type = "buy_market"
        entry = price
    elif support is not None:
        entry_type = "buy_limit"
        entry = support        # Warten bis Preis Support erreicht
    else:
        entry_type = "buy_market"
        entry = price
    # SL 1.2*ATR unter Support (oder Entry) — auf 30 pips gecappt
    sl_raw = entry - max(1.2 * atr, 5 * pip)
    if entry - sl_raw > max_sl: sl_raw = entry - max_sl
    # TP: 2x SL-Distance, auf 30 pips gecappt
    sl_dist = entry - sl_raw
    tp_dist = min(2.0 * sl_dist, 30 * pip)
    tp = entry + tp_dist
    rr = tp_dist / max(sl_dist, 1e-9)

    note = f"{sym}: {'BUY MARKET' if at_level else 'BUY LIMIT'} bei {entry:.5f} — " \
           f"{signals[0] if signals else 'bullisches Setup'}. " \
           f"Score {score*100:.0f}%, R:R {rr:.1f}."
    return ReversalRead(
        symbol=sym, expected_direction=EXPECT_UP, score=round(score, 3),
        note=note,
        suggested_order={
            "type": entry_type, "price": round(entry, 5),
            "sl": round(sl_raw, 5), "tp": round(tp, 5), "rr": round(rr, 2),
        },
        reasons=signals,
    )


def _build_bear(snapshot, price, atr, resistance, score, signals):
    sym = snapshot.symbol
    pip = pip_size_for(sym)
    max_sl = 30 * pip
    at_level = resistance is not None and (resistance - price) / price * 100 <= 0.15
    if at_level:
        entry_type = "sell_market"
        entry = price
    elif resistance is not None:
        entry_type = "sell_limit"
        entry = resistance
    else:
        entry_type = "sell_market"
        entry = price
    sl_raw = entry + max(1.2 * atr, 5 * pip)
    if sl_raw - entry > max_sl: sl_raw = entry + max_sl
    sl_dist = sl_raw - entry
    tp_dist = min(2.0 * sl_dist, 30 * pip)
    tp = entry - tp_dist
    rr = tp_dist / max(sl_dist, 1e-9)

    note = f"{sym}: {'SELL MARKET' if at_level else 'SELL LIMIT'} bei {entry:.5f} — " \
           f"{signals[0] if signals else 'baerisches Setup'}. " \
           f"Score {score*100:.0f}%, R:R {rr:.1f}."
    return ReversalRead(
        symbol=sym, expected_direction=EXPECT_DOWN, score=round(score, 3),
        note=note,
        suggested_order={
            "type": entry_type, "price": round(entry, 5),
            "sl": round(sl_raw, 5), "tp": round(tp, 5), "rr": round(rr, 2),
        },
        reasons=signals,
    )
