"""Smoke tests for the web dashboard and engine state accessors."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from src.config import load_config
from src.main import Engine
from src.web.app import create_app


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    # Point config loader at the repo config but redirect log/journal files
    # into a temp dir so tests do not litter logs/.
    real_root = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(real_root)
    return load_config(real_root / "config.yaml")


@pytest.fixture
def engine(cfg, tmp_path, monkeypatch):
    # Redirect journal to tmp
    monkeypatch.setitem(cfg.raw["logging"], "trade_journal", str(tmp_path / "trades.jsonl"))
    e = Engine(cfg)
    yield e
    e.stop()


def test_snapshot_shape(engine):
    snap = engine.snapshot()
    assert snap["mode"] == "paper"
    assert snap["auto_execute"] is False
    assert "equity" in snap and snap["equity"] > 0
    assert "risk" in snap and "day_pnl" in snap["risk"]
    assert isinstance(snap["symbols"], list) and snap["symbols"]
    assert snap["timeframes"]["entry"] == "M15"


def test_auto_execute_denied_in_paper(engine):
    ok, msg = engine.set_auto_execute(True)
    assert ok is False
    assert "cannot enable" in msg


def test_emergency_stop_engages_kill_switch(engine):
    engine.emergency_stop("test")
    assert engine.risk_state.kill_switch_engaged is True
    assert "test" in engine.risk_state.kill_reason
    assert engine.auto_execute is False


def test_reset_kill_switch(engine):
    engine.emergency_stop("test")
    engine.reset_kill_switch()
    assert engine.risk_state.kill_switch_engaged is False


def test_flask_dashboard_renders(engine, cfg):
    app = create_app(engine, cfg)
    client = app.test_client()
    r = client.get("/")
    assert r.status_code == 200
    assert b"Trading-KI" in r.data


def test_flask_status_endpoint(engine, cfg):
    app = create_app(engine, cfg)
    client = app.test_client()
    r = client.get("/api/status")
    assert r.status_code == 200
    payload = r.get_json()
    assert payload["mode"] == "paper"
    assert "risk" in payload


def test_flask_auto_on_denied_in_paper(engine, cfg):
    app = create_app(engine, cfg)
    client = app.test_client()
    r = client.post("/api/auto/on")
    assert r.status_code == 400
    assert r.get_json()["ok"] is False


def test_flask_emergency_stop_endpoint(engine, cfg):
    app = create_app(engine, cfg)
    client = app.test_client()
    r = client.post("/api/emergency-stop", json={"reason": "smoke test"})
    assert r.status_code == 200
    assert engine.risk_state.kill_switch_engaged
