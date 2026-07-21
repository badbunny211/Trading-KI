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
