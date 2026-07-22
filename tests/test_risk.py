from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from src.risk import guards as G


def _cfg(daily=2.0, weekly=5.0, max_pos=3, spread=None, blackout=(15, 15), news_enabled=False):
    return SimpleNamespace(
        risk={
            "max_daily_loss_pct":   daily,
            "max_weekly_loss_pct":  weekly,
            "max_concurrent_positions": max_pos,
            "max_spread_pips":      spread or {},
            "news_blackout_min_before": blackout[0],
            "news_blackout_min_after":  blackout[1],
        },
        news={"enabled": news_enabled},
    )


class _NewsStub:
    def in_blackout(self, symbol):
        return False, None


def test_daily_kill_switch_engages():
    s = G.new_state(10_000)
    s.day_realized_pnl = -300.0        # 3% loss
    result = G.gate_new_trade(s, _cfg(daily=2.0), "EURUSD", 1.0, _NewsStub())
    assert not result.ok
    assert s.kill_switch_engaged


def test_max_positions_blocks():
    s = G.new_state(10_000)
    s.open_positions = 3
    result = G.gate_new_trade(s, _cfg(max_pos=3), "EURUSD", 1.0, _NewsStub())
    assert not result.ok
    assert "open positions" in result.reason


def test_spread_cap_blocks():
    s = G.new_state(10_000)
    result = G.gate_new_trade(s, _cfg(spread={"EURUSD": 2.0}), "EURUSD", 3.0, _NewsStub())
    assert not result.ok
    assert "spread" in result.reason


def test_daily_rollover_resets_state():
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    s = G.new_state(10_000, now=yesterday)
    s.day_realized_pnl = -100
    s.trades_today = 4
    s.kill_switch_engaged = True
    G.roll_over(s, 9_900, now=datetime.now(timezone.utc))
    assert s.day_realized_pnl == 0.0
    assert s.trades_today == 0
    assert not s.kill_switch_engaged


def test_gate_passes_when_all_ok():
    s = G.new_state(10_000)
    result = G.gate_new_trade(s, _cfg(), "EURUSD", 1.0, _NewsStub())
    assert result.ok


# ---- Session guard ---------------------------------------------------------
def _session_cfg(**overrides):
    """Minimal cfg with `raw.sessions` for the session guard."""
    from types import SimpleNamespace
    base = SimpleNamespace(
        risk={"max_daily_loss_pct": 2.0, "max_weekly_loss_pct": 5.0,
              "max_concurrent_positions": 3,
              "max_spread_pips": {}, "news_blackout_min_before": 15,
              "news_blackout_min_after": 15},
        news={"enabled": False},
        raw={"sessions": {
            "enabled": True,
            "windows": [{"name": "london", "start": "07:00", "end": "16:00"}],
            "weekend_blackout": True,
            **overrides,
        }},
    )
    return base


def test_session_inside_london_window():
    cfg = _session_cfg()
    # Wednesday 2026-01-14 10:00 UTC — inside window
    now = datetime(2026, 1, 14, 10, 0, tzinfo=timezone.utc)
    assert G.check_session(cfg, now=now).ok


def test_session_outside_window_blocks():
    cfg = _session_cfg()
    # Wednesday 2026-01-14 04:00 UTC — before london
    now = datetime(2026, 1, 14, 4, 0, tzinfo=timezone.utc)
    r = G.check_session(cfg, now=now)
    assert not r.ok and "session closed" in r.reason


def test_session_saturday_blocked():
    cfg = _session_cfg()
    # Saturday 2026-01-17 10:00 UTC — weekend blackout
    now = datetime(2026, 1, 17, 10, 0, tzinfo=timezone.utc)
    r = G.check_session(cfg, now=now)
    assert not r.ok and "weekend" in r.reason.lower()


def test_session_friday_after_22_blocked():
    cfg = _session_cfg()
    now = datetime(2026, 1, 16, 22, 30, tzinfo=timezone.utc)
    r = G.check_session(cfg, now=now)
    assert not r.ok


def test_session_sunday_before_22_blocked():
    cfg = _session_cfg()
    now = datetime(2026, 1, 18, 20, 0, tzinfo=timezone.utc)
    r = G.check_session(cfg, now=now)
    assert not r.ok


def test_sl_size_cap_blocks_too_wide_stop():
    from types import SimpleNamespace
    cfg = SimpleNamespace(risk={"max_sl_pips": {"default": 30, "EURUSD": 30}})
    # 50 pips distance on EURUSD → too wide
    r = G.check_sl_size("EURUSD", entry=1.10000, sl=1.09500, cfg=cfg)
    assert not r.ok and "50.0p" in r.reason


def test_sl_size_cap_passes_within_limit():
    from types import SimpleNamespace
    cfg = SimpleNamespace(risk={"max_sl_pips": {"default": 30, "EURUSD": 30}})
    r = G.check_sl_size("EURUSD", entry=1.10000, sl=1.09800, cfg=cfg)  # 20 pips
    assert r.ok


def test_sl_size_cap_uses_gold_pip_size():
    from types import SimpleNamespace
    cfg = SimpleNamespace(risk={"max_sl_pips": {"default": 30, "XAUUSD": 30}})
    # Gold pip = 0.10 → 30 pips = 3.0 USD; distance 5.0 USD → blocked
    r = G.check_sl_size("XAUUSD", entry=2350.0, sl=2345.0, cfg=cfg)
    assert not r.ok


def test_session_disabled_returns_ok():
    cfg = _session_cfg()
    cfg.raw["sessions"]["enabled"] = False
    now = datetime(2026, 1, 17, 10, 0, tzinfo=timezone.utc)   # would fail weekend
    assert G.check_session(cfg, now=now).ok
