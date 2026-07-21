"""Flask web dashboard for Trading-KI.

Runs in the same process as the trading engine. Endpoints:

  GET  /                     dashboard (HTML)
  GET  /api/status           full JSON snapshot for auto-refresh
  POST /api/auto/on          enable AI auto-trading (only if config allows)
  POST /api/auto/off         disable AI auto-trading
  POST /api/emergency-stop   trip kill-switch immediately
  POST /api/reset-kill       reset the kill-switch (starts a new trading window)

Local-only bind (127.0.0.1) by default. If you expose this to your LAN, use a
reverse proxy with auth — the dashboard has no login of its own.
"""

from __future__ import annotations

from functools import wraps
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template, request
from loguru import logger


def create_app(engine, cfg) -> Flask:
    template_dir = Path(__file__).parent / "templates"
    static_dir = Path(__file__).parent / "static"
    static_dir.mkdir(exist_ok=True)
    app = Flask(
        __name__,
        template_folder=str(template_dir),
        static_folder=str(static_dir),
    )
    app.config["JSON_SORT_KEYS"] = False

    def _log_ip(f):
        @wraps(f)
        def wrapper(*a, **kw):
            logger.debug(f"web {request.method} {request.path} from {request.remote_addr}")
            return f(*a, **kw)
        return wrapper

    @app.route("/")
    @_log_ip
    def index() -> Any:
        snap = engine.snapshot()
        return render_template("dashboard.html", snap=snap)

    @app.route("/api/status")
    @_log_ip
    def api_status() -> Any:
        return jsonify(engine.snapshot())

    @app.route("/api/auto/on", methods=["POST"])
    @_log_ip
    def api_auto_on() -> Any:
        ok, msg = engine.set_auto_execute(True)
        return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)

    @app.route("/api/auto/off", methods=["POST"])
    @_log_ip
    def api_auto_off() -> Any:
        ok, msg = engine.set_auto_execute(False)
        return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)

    @app.route("/api/emergency-stop", methods=["POST"])
    @_log_ip
    def api_emergency_stop() -> Any:
        payload = request.get_json(silent=True) or {}
        reason = str(payload.get("reason", "manual browser stop"))[:200]
        engine.emergency_stop(reason)
        return jsonify({"ok": True, "message": f"kill switch engaged: {reason}"})

    @app.route("/api/reset-kill", methods=["POST"])
    @_log_ip
    def api_reset_kill() -> Any:
        engine.reset_kill_switch()
        return jsonify({"ok": True, "message": "kill switch reset"})

    @app.route("/healthz")
    def healthz() -> Any:
        return {"ok": True}

    return app
