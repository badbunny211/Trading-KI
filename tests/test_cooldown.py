"""Tests for the CooldownTracker."""
from datetime import datetime, timedelta, timezone

from src.analysis.cooldown import CooldownTracker, build_reason


def test_first_fire_allowed():
    t = CooldownTracker(min_minutes_per_symbol=60)
    ok, _ = t.can_fire("EURUSD")
    assert ok


def test_second_fire_within_cooldown_blocked():
    now = datetime(2026, 1, 14, 10, 0, tzinfo=timezone.utc)
    t = CooldownTracker(min_minutes_per_symbol=60)
    t.mark_fired("EURUSD", now=now)
    ok, why = t.can_fire("EURUSD", now=now + timedelta(minutes=30))
    assert not ok and "cooldown" in why


def test_fire_after_cooldown_allowed():
    now = datetime(2026, 1, 14, 10, 0, tzinfo=timezone.utc)
    t = CooldownTracker(min_minutes_per_symbol=60)
    t.mark_fired("EURUSD", now=now)
    ok, _ = t.can_fire("EURUSD", now=now + timedelta(minutes=61))
    assert ok


def test_different_symbols_independent():
    now = datetime(2026, 1, 14, 10, 0, tzinfo=timezone.utc)
    t = CooldownTracker(min_minutes_per_symbol=60)
    t.mark_fired("EURUSD", now=now)
    ok, _ = t.can_fire("GBPUSD", now=now + timedelta(minutes=5))
    assert ok


def test_max_per_day_enforced():
    now = datetime(2026, 1, 14, 10, 0, tzinfo=timezone.utc)
    t = CooldownTracker(min_minutes_per_symbol=1, max_per_day=3)
    for i in range(3):
        t.mark_fired(f"S{i}", now=now)
    ok, why = t.can_fire("X", now=now + timedelta(minutes=5))
    assert not ok and "day cap" in why


def test_day_roll_resets_counter():
    day1 = datetime(2026, 1, 14, 23, 30, tzinfo=timezone.utc)
    day2 = datetime(2026, 1, 15, 0, 30, tzinfo=timezone.utc)
    t = CooldownTracker(min_minutes_per_symbol=1, max_per_day=2)
    t.mark_fired("A", now=day1)
    t.mark_fired("B", now=day1)
    assert not t.can_fire("C", now=day1)[0]
    # After midnight the counter resets
    assert t.can_fire("C", now=day2)[0]


def test_build_reason_makes_short_sentence():
    class R:
        regime = "trend"
        direction = "long"
        reasons = ["MTF 4/5 aligned", "RSI 62"]
        grade = "A"
    s = build_reason(R())
    assert "trend" in s and "long" in s and "Grade A" in s
    assert len(s) < 120
