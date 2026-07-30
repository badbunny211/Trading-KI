"""Pushover notifications.

Docs: https://pushover.net/api

A single POST to /1/messages.json. Attachments (charts) are optional. On
network failure we retry with exponential backoff up to 3 times so a
short outage doesn't drop a trade alert.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import requests
from loguru import logger
from tenacity import retry, stop_after_attempt, wait_exponential

from ..analysis.signal import Signal

API = "https://api.pushover.net/1/messages.json"


class Notifier:
    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.token = cfg.secrets.pushover_token
        self.user = cfg.secrets.pushover_user
        self.enabled = bool(self.token and self.user)
        if not self.enabled:
            logger.warning("Pushover disabled — set PUSHOVER_TOKEN and PUSHOVER_USER in .env")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10), reraise=False)
    def _post(self, data: dict[str, Any], attachment: Path | None = None) -> None:
        if not self.enabled:
            logger.debug(f"(pushover disabled) would send: {data.get('title')}: {data.get('message')}")
            return
        files = None
        if attachment and attachment.exists():
            files = {"attachment": ("chart.png", attachment.open("rb"), "image/png")}
        r = requests.post(API, data=data, files=files, timeout=10)
        r.raise_for_status()

    # ---- semantic helpers ---------------------------------------------
    def signal(self, s: Signal, extra: str = "") -> None:
        title = f"[{s.symbol}] {s.direction.upper()} — signal"
        message = _format_signal(s)
        if extra:
            message = f"{extra}\n\n{message}"
        self._send(title, message, kind="signal")

    def reversal(self, r) -> None:
        arrow = "↑" if r.direction == "bullish" else "↓"
        title = f"[{r.symbol}] REVERSAL {arrow} {r.direction.upper()}"
        pats = ", ".join(r.patterns) if r.patterns else "?"
        lines = [
            f"Vertrauen: {int(r.confidence * 100)}%",
            f"Muster:    {pats}",
        ]
        if r.price is not None:
            lines.append(f"Preis:     {r.price:.5f}")
        if r.invalidation is not None:
            lines.append(f"Invalid:   {r.invalidation:.5f}")
        if r.target is not None:
            lines.append(f"Target:    {r.target:.5f}")
        if r.reasons:
            lines.append("Warum:")
            lines.extend(f"  • {reason}" for reason in r.reasons)
        self._send(title, "\n".join(lines), kind="reversal")

    def trade_opened(self, s: Signal, lots: float) -> None:
        title = f"[{s.symbol}] OPENED {s.direction.upper()} {lots} lot"
        message = _format_signal(s) + f"\nSize: {lots} lot"
        self._send(title, message, kind="trade_opened")

    def trade_closed(self, symbol: str, pnl: float, reason: str) -> None:
        title = f"[{symbol}] CLOSED ({reason})"
        message = f"Realized PnL: {pnl:+.2f}"
        self._send(title, message, kind="trade_closed")

    def guard(self, reason: str) -> None:
        self._send("Trading-KI GUARD", reason, kind="guard_triggered")

    def error(self, msg: str) -> None:
        self._send("Trading-KI ERROR", msg, kind="error")

    def daily_summary(self, equity: float, pnl: float, trades: int) -> None:
        self._send(
            "Daily summary",
            f"Equity: {equity:.2f}\nPnL: {pnl:+.2f}\nTrades: {trades}",
            kind="signal",
        )

    def _send(self, title: str, message: str, kind: str, attachment: Path | None = None) -> None:
        prio = int(self.cfg.notifications.get("priority_map", {}).get(kind, 0))
        data = {
            "token":    self.token,
            "user":     self.user,
            "title":    title,
            "message":  message,
            "priority": prio,
        }
        if prio == 2:
            # emergency priority requires retry & expire
            data["retry"] = 60
            data["expire"] = 3600
        try:
            self._post(data, attachment=attachment)
            logger.info(f"pushover: sent [{kind}] {title}")
        except Exception as e:
            logger.error(f"pushover: failed to send {kind}: {e}")


def _format_signal(s: Signal) -> str:
    lines = [
        f"Entry:  {s.entry:.5f}",
        f"SL:     {s.stop_loss:.5f}",
        f"TP:     {s.take_profit:.5f}",
        f"R:R:    {s.rr:.2f}",
        f"Conf:   {int(s.confidence * 100)}%",
    ]
    if s.reasons:
        lines.append("Why:")
        lines.extend(f"  • {r}" for r in s.reasons)
    if s.news_sentiment:
        lines.append(f"News sentiment: {s.news_sentiment:+.2f}")
    return "\n".join(lines)
