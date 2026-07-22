"""Tests for the Day-Ranker (Top-Pick des Tages)."""
from types import SimpleNamespace

from src.analysis.chart_analyzer import ChartRead
from src.analysis.day_ranker import (
    rank_symbol, rank_all, top_pick, build_summary, _grade,
)


def _cfg(min_rr=1.5, spread_cap=0.05):
    return SimpleNamespace(
        risk={
            "min_rr_ratio": min_rr,
            "max_spread_pct": {"default": spread_cap, "EURUSD": 0.02, "XAUUSD": 0.10},
        },
    )


def _snap(rsi=60, adx=28, bbw=0.04, atr_pct=1.5):
    ind = {
        "rsi":  {"value": rsi},
        "adx":  {"value": adx},
        "atr":  {"value": 1.0, "percent_of_price": atr_pct},
        "bollinger_bands": {"width": bbw},
    }
    return SimpleNamespace(indicators=ind)


def _mtf(bull=3, bear=1, neut=1):
    m = {}
    tfs = ["1W","1D","4h","1h","15m"]
    labels = (["bullish"]*bull + ["bearish"]*bear + ["neutral"]*neut)[:len(tfs)]
    for tf, lb in zip(tfs, labels): m[tf] = lb
    return SimpleNamespace(bias_per_tf=m)


def _read(direction="long", regime="trend", rr=2.0, entry=1.10, sl=1.098, tp=1.104, conf=0.75):
    return ChartRead(
        symbol="EURUSD", regime=regime, direction=direction, confidence=conf,
        entry=entry, stop_loss=sl, take_profit=tp, rr=rr,
    )


def test_grade_thresholds():
    assert _grade(0.90) == "A"
    assert _grade(0.72) == "B"
    assert _grade(0.55) == "C"
    assert _grade(0.30) == "D"


def test_perfect_trend_setup_gets_grade_a_or_b():
    r = rank_symbol("EURUSD",
                    snapshot=_snap(rsi=60, adx=32, atr_pct=1.5),
                    mtf=_mtf(bull=4, bear=0, neut=1),
                    read=_read(direction="long", regime="trend", rr=2.5, conf=0.85),
                    cfg=_cfg(),
                    spread_pct=0.010, session_open=True, session_name="London")
    assert r.grade in ("A", "B")
    assert r.direction == "long"
    assert r.score > 0.6


def test_no_direction_capped_at_025():
    r = rank_symbol("EURUSD",
                    snapshot=_snap(),
                    mtf=_mtf(bull=1, bear=1, neut=3),
                    read=_read(direction="", entry=None, sl=None, tp=None, rr=None, conf=0.15),
                    cfg=_cfg(),
                    spread_pct=0.010, session_open=True)
    assert r.score <= 0.25
    assert r.grade == "D"


def test_low_rr_capped():
    r = rank_symbol("EURUSD",
                    snapshot=_snap(),
                    mtf=_mtf(),
                    read=_read(rr=1.2),                # unter min_rr 1.5
                    cfg=_cfg(min_rr=1.5),
                    spread_pct=0.010, session_open=True)
    assert r.score <= 0.25


def test_wide_spread_hurts_score():
    r_ok = rank_symbol("EURUSD",
                       snapshot=_snap(adx=30, atr_pct=1.5),
                       mtf=_mtf(bull=4, bear=0, neut=1),
                       read=_read(rr=2.5, conf=0.85),
                       cfg=_cfg(spread_cap=0.02),
                       spread_pct=0.005, session_open=True)
    r_bad = rank_symbol("EURUSD",
                        snapshot=_snap(adx=30, atr_pct=1.5),
                        mtf=_mtf(bull=4, bear=0, neut=1),
                        read=_read(rr=2.5, conf=0.85),
                        cfg=_cfg(spread_cap=0.02),
                        spread_pct=0.019, session_open=True)
    assert r_ok.score > r_bad.score


def test_session_closed_lowers_score_below_open():
    r_open = rank_symbol("EURUSD",
                         snapshot=_snap(adx=30),
                         mtf=_mtf(bull=4, bear=0, neut=1),
                         read=_read(rr=2.5, conf=0.85),
                         cfg=_cfg(),
                         spread_pct=0.005, session_open=True)
    r_closed = rank_symbol("EURUSD",
                           snapshot=_snap(adx=30),
                           mtf=_mtf(bull=4, bear=0, neut=1),
                           read=_read(rr=2.5, conf=0.85),
                           cfg=_cfg(),
                           spread_pct=0.005, session_open=False)
    assert r_open.score > r_closed.score


def test_top_pick_picks_best_grade_with_direction():
    a = rank_symbol("EURUSD",
                    snapshot=_snap(adx=32),
                    mtf=_mtf(bull=4, bear=0, neut=1),
                    read=_read(rr=2.5, conf=0.85),
                    cfg=_cfg(),
                    spread_pct=0.005, session_open=True)
    b = rank_symbol("GBPUSD",
                    snapshot=_snap(adx=20, bbw=0.05, atr_pct=0.4),
                    mtf=_mtf(bull=1, bear=1, neut=3),
                    read=_read(direction="", entry=None, sl=None, tp=None, rr=None, conf=0.1),
                    cfg=_cfg(),
                    spread_pct=0.010, session_open=True)
    winner = top_pick([b, a])
    assert winner is not None
    assert winner.symbol == "EURUSD"


def test_build_summary_shape():
    items = [
        rank_symbol("EURUSD", snapshot=_snap(adx=32), mtf=_mtf(bull=4, bear=0, neut=1),
                    read=_read(rr=2.5, conf=0.85), cfg=_cfg(),
                    spread_pct=0.005, session_open=True),
        rank_symbol("XAUUSD", snapshot=_snap(adx=15, bbw=0.02, atr_pct=1.0),
                    mtf=_mtf(bull=2, bear=1, neut=2),
                    read=_read(regime="range", rr=1.8, conf=0.6),
                    cfg=_cfg(), spread_pct=0.08, session_open=True),
    ]
    summary = build_summary(items)
    assert "generated_at" in summary
    assert "top_pick" in summary
    assert isinstance(summary["ranked"], list) and len(summary["ranked"]) == 2
    # ranked list is sorted descending
    assert summary["ranked"][0]["score"] >= summary["ranked"][1]["score"]
