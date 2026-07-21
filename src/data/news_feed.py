"""News and economic-calendar feed.

Two lightweight sources are supported:

* **ForexFactory economic calendar (weekly JSON)** — no API key. Gives us
  scheduled high-impact events with time and affected currency; used for
  the news-blackout window.
* **NewsAPI (optional)** — free tier, 100 requests/day; gives us headlines
  we can turn into a rough sentiment tag.

We deliberately keep this module dependency-light and defensive: any
failure returns an empty list and logs a warning. Trading never blocks on
news retrieval.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable

import requests
from loguru import logger


@dataclass
class EconEvent:
    time_utc: datetime
    currency: str
    title: str
    impact: str    # "High" | "Medium" | "Low" | "Holiday"


@dataclass
class Headline:
    time_utc: datetime
    source: str
    title: str
    url: str


FF_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"


class NewsFeed:
    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self._events_cache: list[EconEvent] = []
        self._events_cache_at: datetime | None = None
        self._headlines_cache: dict[str, list[Headline]] = {}
        self._headlines_cache_at: datetime | None = None
        self.currencies: set[str] = {c.upper() for c in cfg.news.get("currencies", [])}

    # ---- Economic calendar ------------------------------------------------
    def economic_events(self, force: bool = False) -> list[EconEvent]:
        if not force and self._is_fresh(self._events_cache_at, minutes=60):
            return self._events_cache
        try:
            r = requests.get(FF_URL, timeout=10)
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            logger.warning(f"news: ForexFactory fetch failed: {e}")
            return self._events_cache

        events: list[EconEvent] = []
        for row in data:
            try:
                cur = str(row.get("country", "")).upper()
                if self.currencies and cur not in self.currencies:
                    continue
                # 'date' is ISO 8601 in ET; ForexFactory feed uses UTC offset.
                dt = datetime.fromisoformat(row["date"].replace("Z", "+00:00"))
                dt = dt.astimezone(timezone.utc)
                events.append(EconEvent(
                    time_utc=dt,
                    currency=cur,
                    title=str(row.get("title", "")),
                    impact=str(row.get("impact", "")).title(),
                ))
            except (KeyError, ValueError) as e:
                logger.debug(f"news: skipped malformed row {row!r}: {e}")
        self._events_cache = events
        self._events_cache_at = datetime.now(timezone.utc)
        logger.info(f"news: loaded {len(events)} calendar events.")
        return events

    def next_high_impact(self, currency: str, within_minutes: int) -> EconEvent | None:
        now = datetime.now(timezone.utc)
        horizon = now + timedelta(minutes=within_minutes)
        for ev in self.economic_events():
            if ev.currency != currency.upper():
                continue
            if ev.impact != "High":
                continue
            if now <= ev.time_utc <= horizon:
                return ev
        return None

    def in_blackout(self, symbol: str) -> tuple[bool, EconEvent | None]:
        """True if we're inside the +/- blackout window of a high-impact event
        for one of the symbol's currencies."""
        risk = self.cfg.risk
        before = int(risk.get("news_blackout_min_before", 15))
        after = int(risk.get("news_blackout_min_after", 15))
        currencies = _symbol_currencies(symbol)
        now = datetime.now(timezone.utc)
        for ev in self.economic_events():
            if ev.impact != "High" or ev.currency not in currencies:
                continue
            if ev.time_utc - timedelta(minutes=before) <= now <= ev.time_utc + timedelta(minutes=after):
                return True, ev
        return False, None

    # ---- Headlines (optional) --------------------------------------------
    def headlines(self, currency: str) -> list[Headline]:
        if not self.cfg.secrets.newsapi_key:
            return []
        if self._is_fresh(self._headlines_cache_at, minutes=int(self.cfg.schedule["news_refresh_minutes"])):
            return self._headlines_cache.get(currency, [])

        query = _newsapi_query(currency)
        try:
            r = requests.get(
                "https://newsapi.org/v2/everything",
                params={
                    "q": query,
                    "language": "en",
                    "sortBy": "publishedAt",
                    "pageSize": 15,
                    "apiKey": self.cfg.secrets.newsapi_key,
                },
                timeout=10,
            )
            r.raise_for_status()
            payload = r.json()
        except Exception as e:
            logger.warning(f"news: NewsAPI fetch failed for {currency}: {e}")
            return []

        heads: list[Headline] = []
        for a in payload.get("articles", []):
            try:
                heads.append(Headline(
                    time_utc=datetime.fromisoformat(a["publishedAt"].replace("Z", "+00:00")),
                    source=a.get("source", {}).get("name", ""),
                    title=a["title"],
                    url=a["url"],
                ))
            except (KeyError, ValueError):
                continue
        self._headlines_cache[currency] = heads
        self._headlines_cache_at = datetime.now(timezone.utc)
        return heads

    def sentiment(self, currency: str) -> float:
        """Naive lexicon score in [-1, 1]. Positive = bullish for `currency`."""
        heads = self.headlines(currency)
        if not heads:
            return 0.0
        pos = {"beats", "surge", "growth", "hawkish", "rate hike", "strong",
               "expands", "rally", "record high", "upgraded", "surplus"}
        neg = {"misses", "plunge", "recession", "dovish", "rate cut", "weak",
               "contracts", "slump", "record low", "downgraded", "deficit",
               "shrinks", "crisis"}
        score = 0
        for h in heads:
            t = h.title.lower()
            score += sum(1 for w in pos if w in t)
            score -= sum(1 for w in neg if w in t)
        return max(-1.0, min(1.0, score / max(1, len(heads))))

    # ---- helpers ---------------------------------------------------------
    @staticmethod
    def _is_fresh(when: datetime | None, minutes: int) -> bool:
        return when is not None and datetime.now(timezone.utc) - when < timedelta(minutes=minutes)


_SYMBOL_CCY: dict[str, tuple[str, ...]] = {
    "EURUSD": ("EUR", "USD"),
    "GBPUSD": ("GBP", "USD"),
    "USDJPY": ("USD", "JPY"),
    "XAUUSD": ("XAU", "USD"),
    "XAGUSD": ("XAG", "USD"),
}


def _symbol_currencies(symbol: str) -> tuple[str, ...]:
    if symbol in _SYMBOL_CCY:
        return _SYMBOL_CCY[symbol]
    if len(symbol) == 6:
        return (symbol[:3], symbol[3:])
    return (symbol,)


def _newsapi_query(currency: str) -> str:
    mapping = {
        "USD": "Federal Reserve OR US CPI OR US jobs",
        "EUR": "ECB OR eurozone inflation",
        "GBP": "Bank of England OR UK inflation",
        "JPY": "Bank of Japan OR yen intervention",
        "XAU": "gold price OR bullion",
        "XAG": "silver price",
    }
    return mapping.get(currency.upper(), currency)
