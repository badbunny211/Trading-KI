"""Notifier factory.

Reads ``notifications.channel`` from ``config.yaml`` and returns the matching
notifier implementation. All notifiers expose the same interface used by the
engine: ``signal``, ``reversal``, ``trade_opened``, ``trade_closed``,
``guard``, ``error``, ``daily_summary``.
"""

from __future__ import annotations

from loguru import logger


def build_notifier(cfg):
    channel = (cfg.notifications.get("channel") or "email").lower()
    if channel == "email":
        from .email import EmailNotifier
        return EmailNotifier(cfg)
    if channel == "pushover":
        from .pushover import Notifier as PushoverNotifier
        return PushoverNotifier(cfg)
    if channel == "none":
        return _NullNotifier()
    logger.warning(f"unknown notification channel {channel!r} — using no-op notifier")
    return _NullNotifier()


class _NullNotifier:
    """Silent notifier used when notifications are disabled."""

    def signal(self, *_a, **_kw) -> None: ...
    def reversal(self, *_a, **_kw) -> None: ...
    def trade_opened(self, *_a, **_kw) -> None: ...
    def trade_closed(self, *_a, **_kw) -> None: ...
    def guard(self, *_a, **_kw) -> None: ...
    def error(self, *_a, **_kw) -> None: ...
    def daily_summary(self, *_a, **_kw) -> None: ...
