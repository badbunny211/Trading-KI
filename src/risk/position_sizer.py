"""Position sizing.

Converts a desired % risk into a broker-legal volume (lots), rounded to
the symbol's volume step, clamped to [volume_min, volume_max].
"""

from __future__ import annotations

import math

from ..data.mt5_feed import SymbolInfo


def _pip_value_per_lot(info: SymbolInfo, account_currency: str) -> float:
    """Approximate pip value in *account currency* per 1 lot.

    Good enough for USD accounts on standard FX + metals. For exotic
    account currencies you should replace this with a proper conversion
    using live cross rates.
    """
    sym = info.symbol.upper()
    pip_size = 10 * info.point if info.digits in (3, 5) else info.point

    # For symbols quoted as XXX/USD, pip value in USD == pip_size * contract_size
    if sym.endswith("USD"):
        return pip_size * info.contract_size

    # USD/JPY: contract 100k USD, pip 0.01, value = 0.01 * 100000 / price_jpy
    if sym.startswith("USD") and sym.endswith("JPY"):
        # We approximate at the mid — good to ~1%
        mid = (info.bid + info.ask) / 2 or 1
        return pip_size * info.contract_size / mid

    # Metals (XAUUSD/XAGUSD) handled by first branch above.
    # Fallback: assume 10 USD / pip / lot (typical FX default)
    return 10.0


def calc_lot_size(
    account_equity: float,
    account_currency: str,
    risk_pct: float,
    stop_distance_price: float,
    info: SymbolInfo,
) -> float:
    """Return the lot size such that a stop-loss hit ≈ risk_pct of equity.

    Args:
        account_equity: current equity.
        risk_pct: 0.5 == 0.5 %.
        stop_distance_price: |entry - stop_loss| in price units.
        info: symbol info.
    """
    if stop_distance_price <= 0 or account_equity <= 0:
        return 0.0
    pip_size = 10 * info.point if info.digits in (3, 5) else info.point
    stop_pips = stop_distance_price / pip_size
    if stop_pips <= 0:
        return 0.0

    risk_money = account_equity * (risk_pct / 100.0)
    pip_value = _pip_value_per_lot(info, account_currency)
    if pip_value <= 0:
        return 0.0

    raw = risk_money / (stop_pips * pip_value)

    # Round DOWN to the volume step so we never exceed the risk budget.
    step = info.volume_step or 0.01
    lots = math.floor(raw / step) * step
    lots = max(info.volume_min, min(info.volume_max, lots))
    if lots < info.volume_min:
        return 0.0
    return round(lots, 2)
