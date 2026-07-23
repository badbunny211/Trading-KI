"""Signal Cooldown — Rate-Limiting pro Symbol.

Verhindert dass die KI unabhaengig vom Setup-Score im Sekundentakt neue
Signale feuert. Pro Symbol darf nur alle N Minuten ein neues Signal
raus. Ein zusaetzlicher globaler Cap deckelt die Gesamtzahl der
Signale pro Tag.

Wird in `main.py` VOR der Signal-Emission geprueft. Der Cooldown ist
absichtlich prozess-lokal (kein Redis, keine DB) — der Neustart der
Engine setzt ihn zurueck, das ist bei einem klaren Neustart auch das
Gewuenschte.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class CooldownTracker:
    """Threadsicher genug fuer den Single-Thread-Scheduler."""
    min_minutes_per_symbol: int = 60
    max_per_day: int = 20
    _last_fire: dict[str, datetime] = field(default_factory=dict)
    _day_bucket: str = ""
    _day_count: int = 0

    def _today_key(self, now: datetime) -> str:
        return now.strftime("%Y-%m-%d")

    def can_fire(self, symbol: str, now: datetime | None = None) -> tuple[bool, str]:
        """Return (allowed, reason). Reason is empty when allowed."""
        now = now or datetime.now(timezone.utc)
        today = self._today_key(now)
        if today != self._day_bucket:
            self._day_bucket = today
            self._day_count = 0
        if self._day_count >= self.max_per_day:
            return False, f"day cap reached ({self.max_per_day} signals today)"
        last = self._last_fire.get(symbol)
        if last is not None:
            elapsed = (now - last).total_seconds() / 60.0
            if elapsed < self.min_minutes_per_symbol:
                wait = self.min_minutes_per_symbol - elapsed
                return False, f"cooldown — {symbol} needs {wait:.0f} more min"
        return True, ""

    def mark_fired(self, symbol: str, now: datetime | None = None) -> None:
        now = now or datetime.now(timezone.utc)
        today = self._today_key(now)
        if today != self._day_bucket:
            self._day_bucket = today
            self._day_count = 0
        self._last_fire[symbol] = now
        self._day_count += 1

    def status(self, now: datetime | None = None) -> dict[str, str]:
        """Human-readable snapshot for the dashboard."""
        now = now or datetime.now(timezone.utc)
        out: dict[str, str] = {}
        for sym, last in self._last_fire.items():
            elapsed = (now - last).total_seconds() / 60.0
            if elapsed < self.min_minutes_per_symbol:
                remaining = self.min_minutes_per_symbol - elapsed
                out[sym] = f"cooldown {remaining:.0f} min"
            else:
                out[sym] = "ready"
        return out


def build_reason(ranked, snapshot=None) -> str:
    """Verdichtet die Ranker-Faktoren zu einem lesbaren Satz."""
    parts: list[str] = []
    parts.append(f"{ranked.regime}-regime")
    if ranked.direction:
        parts.append(ranked.direction)
    # top-2 reasons of the ranker
    for r in (ranked.reasons or [])[:2]:
        parts.append(r)
    parts.append(f"Grade {ranked.grade}")
    return " · ".join(parts)
