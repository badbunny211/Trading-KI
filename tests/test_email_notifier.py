"""Tests for the SMTP email notifier."""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from src.analysis.reversal_detector import ReversalRead
from src.analysis.signal import Signal
from src.notify import email as email_mod
from src.notify.email import EmailNotifier


def _flush_pool():
    """Block until the background sender has processed queued work."""
    email_mod._SEND_POOL.submit(lambda: None).result(timeout=5)


def _cfg():
    return SimpleNamespace(
        notifications={"priority_map": {}},
    )


def _env(**over):
    base = {
        "EMAIL_SMTP_HOST": "smtp.example.com",
        "EMAIL_SMTP_PORT": "465",
        "EMAIL_SMTP_USER": "user@example.com",
        "EMAIL_SMTP_PASSWORD": "secret",
        "EMAIL_FROM": "user@example.com",
        "EMAIL_TO": "trader@example.com",
    }
    base.update(over)
    return base


def test_notifier_disabled_when_credentials_missing(monkeypatch):
    for k in ("EMAIL_SMTP_HOST", "EMAIL_SMTP_USER",
              "EMAIL_SMTP_PASSWORD", "EMAIL_TO"):
        monkeypatch.delenv(k, raising=False)
    n = EmailNotifier(_cfg())
    assert not n.enabled
    # Calling into a disabled notifier is a no-op (must not raise)
    n.reversal(ReversalRead(symbol="XAUUSD", direction="bullish", confidence=0.7))


def test_reversal_sends_ssl_when_port_is_465(monkeypatch):
    for k, v in _env().items():
        monkeypatch.setenv(k, v)
    with patch("src.notify.email.smtplib.SMTP_SSL") as smtp_ssl:
        server = smtp_ssl.return_value.__enter__.return_value
        n = EmailNotifier(_cfg())
        assert n.enabled
        n.reversal(ReversalRead(
            symbol="XAUUSD", direction="bullish", confidence=0.72,
            patterns=["Bullish Pin Bar", "RSI Oversold"],
            reasons=["Docht bei 2000.0"],
            price=2001.5, invalidation=1999.9, target=2010.0,
        ))
        _flush_pool()
    smtp_ssl.assert_called_once()
    server.login.assert_called_once_with("user@example.com", "secret")
    server.send_message.assert_called_once()


def test_reversal_uses_starttls_when_port_is_587(monkeypatch):
    for k, v in _env(EMAIL_SMTP_PORT="587").items():
        monkeypatch.setenv(k, v)
    with patch("src.notify.email.smtplib.SMTP") as smtp:
        server = smtp.return_value.__enter__.return_value
        n = EmailNotifier(_cfg())
        n.reversal(ReversalRead(symbol="EURUSD", direction="bearish",
                                confidence=0.65, patterns=["Bearish Engulfing"]))
        _flush_pool()
    smtp.assert_called_once()
    server.starttls.assert_called_once()
    server.send_message.assert_called_once()


def test_signal_body_contains_key_numbers(monkeypatch):
    for k, v in _env().items():
        monkeypatch.setenv(k, v)
    with patch("src.notify.email.smtplib.SMTP_SSL") as smtp_ssl:
        server = smtp_ssl.return_value.__enter__.return_value
        sent = {}

        def _capture(msg):
            sent["subject"] = msg["Subject"]
            sent["body"] = msg.get_content()

        server.send_message.side_effect = _capture
        n = EmailNotifier(_cfg())
        from datetime import datetime, timezone
        s = Signal(
            time_utc=datetime.now(tz=timezone.utc),
            symbol="XAUUSD", direction="long",
            entry=2000.0, stop_loss=1990.0, take_profit=2020.0,
            rr=2.0, confidence=0.75, reasons=["trend bull"],
            detectors=["tv_trend"],
        )
        n.signal(s)
        _flush_pool()
    assert "XAUUSD" in sent["subject"]
    assert "LONG" in sent["subject"]
    assert "2000" in sent["body"]
    assert "2020" in sent["body"]
