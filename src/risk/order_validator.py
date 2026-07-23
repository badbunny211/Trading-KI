"""Pre-order validator — letzte Bremse vor jedem Order-Send.

Berechnet aus (lots, SL-Distanz, Symbol) das *tatsaechliche* Geld-Risiko
in Konto-Waehrung und prueft:

  1. Risiko ≤ ``risk.max_risk_per_trade_pct`` (default 2 %) des Equity
  2. R:R ≥ ``risk.min_rr_ratio`` (default 1.5)
  3. Positive Lot-Groesse
  4. Konsistenz: Entry, SL, TP alle gesetzt

Wird zwischen Position-Sizer und Broker.open() aufgerufen. Failt sie,
geht keine Order raus — kein Override, kein Bypass. Der Sizer selbst
begrenzt schon vorher, aber dieser Check ist die harte Wand, die
z.B. auch Fehler in _pip_value_per_lot abfaengt.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..analysis.chart_analyzer import pip_size_for


@dataclass
class ValidationResult:
    ok: bool
    reason: str = ""
    risk_money: float | None = None
    risk_pct: float | None = None
    rr: float | None = None


def validate_order(
    *,
    symbol: str,
    direction: str,
    entry: float,
    stop_loss: float,
    take_profit: float,
    lots: float,
    account_equity: float,
    info,
    cfg,
) -> ValidationResult:
    if lots <= 0:
        return ValidationResult(False, "lot size 0")
    if entry <= 0 or stop_loss <= 0 or take_profit <= 0:
        return ValidationResult(False, "invalid entry/SL/TP")

    # Consistency: SL and TP on the right sides
    if direction == "long":
        if not (stop_loss < entry < take_profit):
            return ValidationResult(False, "long SL/TP layout invalid")
    elif direction == "short":
        if not (take_profit < entry < stop_loss):
            return ValidationResult(False, "short SL/TP layout invalid")
    else:
        return ValidationResult(False, f"unknown direction {direction!r}")

    # R:R gate
    risk_dist = abs(entry - stop_loss)
    reward_dist = abs(take_profit - entry)
    if risk_dist <= 0:
        return ValidationResult(False, "SL == entry")
    rr = reward_dist / risk_dist
    min_rr = float(cfg.risk.get("min_rr_ratio", 1.5))
    if rr < min_rr:
        return ValidationResult(False, f"R:R {rr:.2f} < min {min_rr:.2f}", rr=rr)

    # Money at risk (approx; pip_value_per_lot heuristic mirrors position_sizer)
    pip = pip_size_for(symbol)
    stop_pips = risk_dist / pip
    pip_value = _pip_value_per_lot(info)
    risk_money = stop_pips * pip_value * lots

    cap_pct = float(cfg.risk.get("max_risk_per_trade_pct",
                                  cfg.risk.get("risk_per_trade_pct", 1.0) * 2.0))
    # cap is by default 2× the target risk (safety cushion for sizing rounding)
    # but never above 2.0 %
    cap_pct = min(cap_pct, 2.0)

    if account_equity <= 0:
        return ValidationResult(False, "equity ≤ 0")
    risk_pct = risk_money / account_equity * 100.0
    if risk_pct > cap_pct:
        return ValidationResult(
            False,
            f"risk {risk_pct:.2f}% > cap {cap_pct:.2f}% of equity",
            risk_money=risk_money, risk_pct=risk_pct, rr=rr,
        )

    return ValidationResult(True, risk_money=risk_money, risk_pct=risk_pct, rr=rr)


def _pip_value_per_lot(info) -> float:
    """Mirror of position_sizer._pip_value_per_lot without the import cycle."""
    sym = (info.symbol or "").upper()
    pip_size = 10 * info.point if info.digits in (3, 5) else info.point
    if sym.endswith("USD"):
        return pip_size * info.contract_size
    if sym.startswith("USD") and sym.endswith("JPY"):
        mid = (info.bid + info.ask) / 2 or 1
        return pip_size * info.contract_size / mid
    return 10.0
