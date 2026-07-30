"""E-Mail notifications via SMTP.

Sends plain-text messages with an HTML fallback. Uses ``smtplib`` from the
stdlib — no extra dependency. Config comes from ``.env``:

    EMAIL_SMTP_HOST=smtp.gmail.com
    EMAIL_SMTP_PORT=465                 # 465 = SSL, 587 = STARTTLS, 25 = plain
    EMAIL_SMTP_USER=you@example.com
    EMAIL_SMTP_PASSWORD=app-password
    EMAIL_FROM=you@example.com          # optional, defaults to EMAIL_SMTP_USER
    EMAIL_TO=you@example.com            # comma-separated for multiple recipients

The notifier is a no-op if the SMTP credentials are missing so paper-runs on
a machine without mail credentials just log and keep going.
"""

from __future__ import annotations

import os
import smtplib
import ssl
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from typing import Any

from loguru import logger
from tenacity import retry, stop_after_attempt, wait_exponential

from ..analysis.signal import Signal


# Shared background sender — one thread is enough (SMTP is IO-bound and rare).
# A blocking SMTP call must never freeze the trading tick loop; queueing the
# work here decouples delivery latency from the poller.
_SEND_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tk-mail")


class EmailNotifier:
    """Semantic notifier that talks SMTP."""

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.host = os.getenv("EMAIL_SMTP_HOST", "").strip()
        self.port = _int_or(os.getenv("EMAIL_SMTP_PORT"), 465)
        self.user = os.getenv("EMAIL_SMTP_USER", "").strip()
        self.password = os.getenv("EMAIL_SMTP_PASSWORD", "").strip()
        self.mail_from = os.getenv("EMAIL_FROM", "").strip() or self.user
        raw_to = os.getenv("EMAIL_TO", "").strip() or self.user
        self.mail_to = [addr.strip() for addr in raw_to.split(",") if addr.strip()]
        self.enabled = bool(self.host and self.user and self.password and self.mail_to)
        if not self.enabled:
            logger.warning(
                "Email disabled — set EMAIL_SMTP_HOST, EMAIL_SMTP_USER, "
                "EMAIL_SMTP_PASSWORD and EMAIL_TO in .env"
            )

    # ---- semantic helpers ------------------------------------------------
    def signal(self, s: Signal, extra: str = "") -> None:
        subject = f"[Trading-KI · {s.symbol}] {s.direction.upper()} Signal"
        body = _format_signal(s)
        if extra:
            body = f"{extra}\n\n{body}"
        self._send(subject, body, kind="signal")

    def reversal(self, r) -> None:
        arrow = "↑" if r.direction == "bullish" else "↓"
        subject = f"[Trading-KI · {r.symbol}] Wende {arrow} {r.direction.upper()} " \
                  f"({int(r.confidence * 100)}%)"
        pats = ", ".join(r.patterns) if r.patterns else "?"
        lines = [
            f"Symbol:     {r.symbol}",
            f"Richtung:   {r.direction.upper()}",
            f"Vertrauen:  {int(r.confidence * 100)}%",
            f"Muster:     {pats}",
        ]
        if r.price is not None:
            lines.append(f"Preis:      {r.price:.5f}")
        if r.invalidation is not None:
            lines.append(f"Invalid @:  {r.invalidation:.5f}  (Stop-Anker)")
        if r.target is not None:
            lines.append(f"Target @:   {r.target:.5f}   (erstes TP-Ziel)")
        if r.reasons:
            lines.append("")
            lines.append("Warum die KI eine Wende sieht:")
            lines.extend(f"  • {reason}" for reason in r.reasons)
        if r.warnings:
            lines.append("")
            lines.append("Warnungen:")
            lines.extend(f"  • {w}" for w in r.warnings)
        self._send(subject, "\n".join(lines), kind="reversal")

    def trade_opened(self, s: Signal, lots: float) -> None:
        subject = f"[Trading-KI · {s.symbol}] OPENED {s.direction.upper()} {lots} lot"
        body = _format_signal(s) + f"\nSize: {lots} lot"
        self._send(subject, body, kind="trade_opened")

    def trade_closed(self, symbol: str, pnl: float, reason: str) -> None:
        subject = f"[Trading-KI · {symbol}] CLOSED ({reason})"
        body = f"Realized PnL: {pnl:+.2f}"
        self._send(subject, body, kind="trade_closed")

    def guard(self, reason: str) -> None:
        self._send("[Trading-KI] Risk Guard ausgelöst", reason, kind="guard_triggered")

    def error(self, msg: str) -> None:
        self._send("[Trading-KI] ERROR", msg, kind="error")

    def daily_summary(self, equity: float, pnl: float, trades: int) -> None:
        body = f"Equity: {equity:.2f}\nDay PnL: {pnl:+.2f}\nTrades: {trades}"
        self._send("[Trading-KI] Tagesbilanz", body, kind="signal")

    # ---- transport -------------------------------------------------------
    def _send(self, subject: str, body: str, kind: str) -> None:
        if not self.enabled:
            logger.debug(f"(email disabled) would send [{kind}] {subject}")
            return
        _SEND_POOL.submit(self._deliver, subject, body, kind)

    def _deliver(self, subject: str, body: str, kind: str) -> None:
        try:
            self._send_smtp(subject, body)
            logger.info(f"email: sent [{kind}] {subject}")
        except Exception as e:
            logger.error(f"email: failed to send {kind}: {e}")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10),
           reraise=True)
    def _send_smtp(self, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self.mail_from
        msg["To"] = ", ".join(self.mail_to)
        msg.set_content(body)

        if self.port == 465:
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(self.host, self.port, context=ctx, timeout=15) as s:
                s.login(self.user, self.password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(self.host, self.port, timeout=15) as s:
                s.ehlo()
                if self.port == 587:
                    s.starttls(context=ssl.create_default_context())
                    s.ehlo()
                if self.user and self.password:
                    s.login(self.user, self.password)
                s.send_message(msg)


def _format_signal(s: Signal) -> str:
    lines = [
        f"Symbol:  {s.symbol}",
        f"Seite:   {s.direction.upper()}",
        f"Entry:   {s.entry:.5f}",
        f"SL:      {s.stop_loss:.5f}",
        f"TP:      {s.take_profit:.5f}",
        f"R:R:     {s.rr:.2f}",
        f"Conf:    {int(s.confidence * 100)}%",
    ]
    if s.reasons:
        lines.append("")
        lines.append("Warum:")
        lines.extend(f"  • {r}" for r in s.reasons)
    if s.news_sentiment:
        lines.append(f"News:    {s.news_sentiment:+.2f}")
    return "\n".join(lines)


def _int_or(value: str | None, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except ValueError:
        return default
