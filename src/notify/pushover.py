"""Pushover notifications — Handy-Push für Trades, Signale, Alerts.

Docs: https://pushover.net/api

Ein POST auf /1/messages.json. Bei Netzwerkfehler kurzer Retry-Backoff
(bis zu 3 Versuche) damit ein kurzer Aussetzer keinen Trade-Alarm
schluckt. Der aktuelle Konfigurations- und Sende-Status wird in den
Dashboard-State geschrieben, damit im Browser sichtbar ist ob das Handy
tatsächlich alarmiert wird.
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
    def __init__(self, cfg, state=None) -> None:
        self.cfg = cfg
        self.state = state                    # optional DashboardState hook
        self.token = cfg.secrets.pushover_token
        self.user = cfg.secrets.pushover_user
        self.enabled = bool(self.token and self.user)
        self._sends_ok = 0
        self._sends_failed = 0
        if not self.enabled:
            logger.warning(
                "Pushover disabled — set PUSHOVER_TOKEN and PUSHOVER_USER in .env "
                "to receive push notifications on your phone."
            )
        if self.state is not None:
            self.state.update_notifier(configured=self.enabled)

    # ---- infra ---------------------------------------------------------
    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10), reraise=True)
    def _post(self, data: dict[str, Any], attachment: Path | None = None) -> None:
        files = None
        if attachment and attachment.exists():
            files = {"attachment": ("chart.png", attachment.open("rb"), "image/png")}
        r = requests.post(API, data=data, files=files, timeout=10)
        r.raise_for_status()

    def _send(self, title: str, message: str, kind: str, attachment: Path | None = None) -> bool:
        prio = int(self.cfg.notifications.get("priority_map", {}).get(kind, 0))
        if not self.enabled:
            logger.debug(f"(pushover disabled) would send [{kind}] {title}: {message}")
            if self.state is not None:
                self.state.note_notifier_send(kind, title, ok=False, error="not configured")
            return False
        data = {
            "token":    self.token,
            "user":     self.user,
            "title":    title,
            "message":  message,
            "priority": prio,
        }
        if prio == 2:
            data["retry"] = 60
            data["expire"] = 3600
        try:
            self._post(data, attachment=attachment)
            self._sends_ok += 1
            logger.info(f"pushover: sent [{kind}] {title}")
            if self.state is not None:
                self.state.note_notifier_send(kind, title, ok=True)
            return True
        except Exception as e:
            self._sends_failed += 1
            logger.error(f"pushover: failed [{kind}] {title}: {e}")
            if self.state is not None:
                self.state.note_notifier_send(kind, title, ok=False, error=str(e))
            return False

    # ---- semantic helpers ---------------------------------------------
    def signal(self, s: Signal, extra: str = "") -> None:
        title = f"[{s.symbol}] {s.direction.upper()} — signal"
        message = _format_signal(s)
        if extra:
            message = f"{extra}\n\n{message}"
        self._send(title, message, kind="signal")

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

    def test(self) -> bool:
        """Manuelle Test-Push (aus dem Dashboard-Button)."""
        return self._send(
            "Trading-KI Test-Push",
            "Wenn Du das hier auf dem Handy siehst, ist Pushover korrekt "
            "konfiguriert. Du bekommst ab jetzt Signale, geöffnete und "
            "geschlossene Trades, Kill-Switch-Events und tägliche "
            "Zusammenfassung.",
            kind="signal",
        )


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
