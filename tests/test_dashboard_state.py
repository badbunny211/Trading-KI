"""Tests for the thread-safe DashboardState container."""
from src.dashboard.state import DashboardState, SymbolCard


def test_auto_trading_toggle_roundtrips():
    st = DashboardState()
    assert st.auto_trading_on is False
    st.set_auto_trading(True)
    assert st.auto_trading_on is True
    st.set_auto_trading(False)
    assert st.auto_trading_on is False


def test_kill_release_is_one_shot():
    st = DashboardState()
    assert st.consume_kill_release() is False
    st.request_kill_release()
    assert st.consume_kill_release() is True
    assert st.consume_kill_release() is False


def test_emergency_stop_locks_auto_trading():
    st = DashboardState()
    st.set_auto_trading(True)
    st.emergency_stop()
    assert st.emergency_stopped
    assert st.auto_trading_on is False


def test_upsert_symbol_and_json_view():
    st = DashboardState()
    st.upsert_symbol(SymbolCard(symbol="BTCUSDT", price=65000.0,
                                regime="trend", direction="long",
                                confidence=0.72))
    st.update_account(equity=10_000.0, day_pnl=12.5, week_pnl=30.0,
                      open_positions=1, trades_today=1,
                      kill_switch_engaged=False, kill_reason="")
    view = st.json()
    assert view["equity"] == 10_000.0
    assert view["symbols"]["BTCUSDT"]["regime"] == "trend"
    assert view["symbols"]["BTCUSDT"]["updated_at"]  # stamped by upsert


def test_symbol_card_carries_intraday_series():
    st = DashboardState()
    st.upsert_symbol(SymbolCard(
        symbol="EURUSD", price=1.101, regime="trend", direction="long",
        confidence=0.7, intraday=[[1_700_000_000_000, 1.100], [1_700_000_060_000, 1.101]],
        day_change_pct=0.091,
    ))
    view = st.json()
    card = view["symbols"]["EURUSD"]
    assert card["intraday"] == [[1_700_000_000_000, 1.100], [1_700_000_060_000, 1.101]]
    assert round(card["day_change_pct"], 3) == 0.091


def test_events_and_signals_have_bounded_history():
    st = DashboardState()
    for i in range(300):
        st.log_event("tick", f"e{i}")
        st.log_signal({"symbol": "BTCUSDT", "direction": "long",
                       "entry": 1.0, "stop_loss": 0.9, "take_profit": 1.2})
    view = st.json()
    assert len(view["events"]) == 200
    assert len(view["signals"]) == 100
