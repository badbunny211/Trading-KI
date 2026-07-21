"""Lightweight browser dashboard — stdlib only.

Serves an HTML shell that polls ``/api/state`` every N seconds and renders a
single-page dashboard. Control endpoints:

    POST /api/auto-trading    body: {"on": true|false}
    POST /api/kill/release    no body — allows the engine to reset the kill switch
    POST /api/emergency-stop  no body — immediately disables auto-trading
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from loguru import logger

from .state import DashboardState


HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>Trading-KI Dashboard</title>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<style>
:root {
  --bg:#0d1117; --panel:#161b22; --border:#30363d; --fg:#e6edf3;
  --muted:#8b949e; --up:#3fb950; --down:#f85149; --warn:#d29922; --info:#58a6ff;
}
* { box-sizing: border-box; }
body { margin:0; font-family:-apple-system, Segoe UI, Roboto, sans-serif; background:var(--bg); color:var(--fg); }
header { padding:16px 24px; border-bottom:1px solid var(--border); display:flex; align-items:center; justify-content:space-between; }
h1 { margin:0; font-size:18px; letter-spacing:0.02em; }
.tag { display:inline-block; padding:2px 8px; border-radius:10px; font-size:12px; margin-left:8px; }
.tag.paper { background:#238636; }
.tag.live { background:#da3633; }
.tag.demo { background:#1f6feb; }
.grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:16px; padding:16px; }
.card { background:var(--panel); border:1px solid var(--border); border-radius:8px; padding:14px; }
.card h2 { margin:0 0 10px; font-size:14px; text-transform:uppercase; color:var(--muted); letter-spacing:0.08em; }
.kpi { display:flex; align-items:baseline; gap:8px; }
.kpi .num { font-size:26px; font-weight:600; }
.kpi .sub { color:var(--muted); font-size:12px; }
.up { color:var(--up); } .down { color:var(--down); } .warn { color:var(--warn); }
button { padding:8px 12px; border-radius:6px; border:1px solid var(--border); background:#21262d; color:var(--fg); cursor:pointer; }
button:hover { background:#30363d; }
button.on { background:var(--up); border-color:var(--up); }
button.off { background:#21262d; }
button.danger { background:var(--down); border-color:var(--down); }
button.warn { background:var(--warn); border-color:var(--warn); color:#000; }
.controls { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
.table { width:100%; border-collapse:collapse; }
.table th, .table td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--border); font-size:13px; }
.table th { color:var(--muted); font-weight:500; text-transform:uppercase; font-size:11px; letter-spacing:0.08em; }
.badge { display:inline-block; padding:2px 6px; border-radius:4px; font-size:11px; text-transform:uppercase; letter-spacing:0.05em; }
.badge.trend { background:#1f6feb; }
.badge.range { background:#6e7681; }
.badge.against_grain { background:#a371f7; }
.badge.unknown { background:#30363d; }
.badge.long { background:var(--up); color:#000; }
.badge.short { background:var(--down); color:#fff; }
.small { font-size:11px; color:var(--muted); }
.log { max-height:360px; overflow-y:auto; font-family:ui-monospace, SFMono-Regular, Menlo, monospace; font-size:12px; }
.log div { padding:2px 0; border-bottom:1px dashed #21262d; }
.footer { padding:16px 24px; color:var(--muted); font-size:12px; }
</style>
</head>
<body>
<header>
  <div>
    <h1>Trading-KI Dashboard <span id="mode-tag" class="tag paper">paper</span></h1>
    <div class="small">last update <span id="now"></span> — started <span id="started_at"></span></div>
  </div>
  <div class="controls">
    <button id="btn-auto" class="off">Auto-Trading: OFF</button>
    <button id="btn-kill" class="warn">Kill-Switch aufheben</button>
    <button id="btn-stop" class="danger">NOT-STOPP</button>
  </div>
</header>

<div class="grid">
  <div class="card">
    <h2>Equity</h2>
    <div class="kpi"><span class="num" id="equity">–</span><span class="sub">USD</span></div>
    <div class="small">Day PnL <span id="day_pnl"></span> · Week PnL <span id="week_pnl"></span></div>
  </div>
  <div class="card">
    <h2>Positions</h2>
    <div class="kpi"><span class="num" id="open_positions">–</span><span class="sub">open</span></div>
    <div class="small">trades today <span id="trades_today"></span></div>
  </div>
  <div class="card">
    <h2>Kill Switch</h2>
    <div class="kpi"><span class="num" id="kill">–</span></div>
    <div class="small" id="kill_reason"></div>
  </div>
  <div class="card">
    <h2>Auto-Trading</h2>
    <div class="kpi"><span class="num" id="auto">–</span></div>
    <div class="small" id="live_note"></div>
  </div>
</div>

<div class="grid">
  <div class="card" style="grid-column: 1 / -1;">
    <h2>Symbols</h2>
    <table class="table">
      <thead>
        <tr>
          <th>Symbol</th><th>Regime</th><th>Dir</th><th>Conf</th>
          <th>Price</th><th>Entry</th><th>SL</th><th>TP</th><th>R:R</th>
          <th>Macro</th><th>Updated</th>
        </tr>
      </thead>
      <tbody id="symbols"></tbody>
    </table>
  </div>
</div>

<div class="grid">
  <div class="card">
    <h2>Signal Feed</h2>
    <div class="log" id="signals"></div>
  </div>
  <div class="card">
    <h2>Event Log</h2>
    <div class="log" id="events"></div>
  </div>
</div>

<div class="footer">Trading-KI · TradingView-MCP data source · dashboard refreshes every REFRESH_SECs</div>

<script>
const REFRESH_SEC = REFRESH_PLACEHOLDER;

function fmtNum(v, digits=2) {
  if (v === null || v === undefined || isNaN(v)) return "–";
  return Number(v).toLocaleString(undefined, {minimumFractionDigits: digits, maximumFractionDigits: digits});
}

function cls(v){ return v > 0 ? "up" : v < 0 ? "down" : ""; }

async function fetchState() {
  const r = await fetch("/api/state");
  const s = await r.json();
  document.getElementById("mode-tag").className = "tag " + s.trading_mode;
  document.getElementById("mode-tag").textContent = s.trading_mode + (s.live_execution_confirmed && s.trading_mode==="live" ? " ⚠︎" : "");
  document.getElementById("now").textContent = s.now;
  document.getElementById("started_at").textContent = s.started_at;
  document.getElementById("equity").textContent = fmtNum(s.equity);
  const dp = document.getElementById("day_pnl"); dp.textContent = fmtNum(s.day_pnl); dp.className = cls(s.day_pnl);
  const wp = document.getElementById("week_pnl"); wp.textContent = fmtNum(s.week_pnl); wp.className = cls(s.week_pnl);
  document.getElementById("open_positions").textContent = s.open_positions;
  document.getElementById("trades_today").textContent = s.trades_today;
  const kill = document.getElementById("kill");
  kill.textContent = s.kill_switch_engaged ? "ENGAGED" : "OK";
  kill.className = "num " + (s.kill_switch_engaged ? "down" : "up");
  document.getElementById("kill_reason").textContent = s.kill_reason || "";
  const auto = document.getElementById("auto");
  auto.textContent = s.auto_trading_on ? "ON" : "OFF";
  auto.className = "num " + (s.auto_trading_on ? "up" : "warn");
  document.getElementById("live_note").textContent =
    (s.trading_mode === "live" && s.live_execution_confirmed && s.auto_trading_on)
      ? "REAL orders are being sent." : "Signals-only unless all 4 keys are on.";

  const btnAuto = document.getElementById("btn-auto");
  btnAuto.className = s.auto_trading_on ? "on" : "off";
  btnAuto.textContent = "Auto-Trading: " + (s.auto_trading_on ? "AN" : "AUS");

  const symsEl = document.getElementById("symbols");
  symsEl.innerHTML = "";
  const rows = Object.values(s.symbols).sort((a,b) => a.symbol.localeCompare(b.symbol));
  for (const c of rows) {
    const dirBadge = c.direction ? `<span class="badge ${c.direction}">${c.direction}</span>` : "<span class='small'>—</span>";
    symsEl.insertAdjacentHTML("beforeend", `
      <tr>
        <td><strong>${c.symbol}</strong></td>
        <td><span class="badge ${c.regime}">${c.regime.replace('_',' ')}</span></td>
        <td>${dirBadge}</td>
        <td>${fmtNum(c.confidence*100, 0)}%</td>
        <td>${fmtNum(c.price, 4)}</td>
        <td>${c.entry ? fmtNum(c.entry, 4) : "–"}</td>
        <td>${c.stop_loss ? fmtNum(c.stop_loss, 4) : "–"}</td>
        <td>${c.take_profit ? fmtNum(c.take_profit, 4) : "–"}</td>
        <td>${c.rr ? fmtNum(c.rr,2) : "–"}</td>
        <td class="small">${c.macro_note || ""}</td>
        <td class="small">${c.updated_at || ""}</td>
      </tr>
    `);
  }

  const sigs = document.getElementById("signals");
  sigs.innerHTML = "";
  for (const sg of s.signals.slice().reverse().slice(0, 30)) {
    sigs.insertAdjacentHTML("beforeend",
      `<div>[${sg.time}] <strong>${sg.symbol}</strong> ${sg.direction} @ ${fmtNum(sg.entry,4)} SL ${fmtNum(sg.stop_loss,4)} TP ${fmtNum(sg.take_profit,4)} · conf ${fmtNum((sg.confidence||0)*100,0)}%</div>`);
  }
  const evs = document.getElementById("events");
  evs.innerHTML = "";
  for (const ev of s.events.slice().reverse().slice(0, 60)) {
    evs.insertAdjacentHTML("beforeend",
      `<div>[${ev.time}] <em>${ev.kind}</em> — ${ev.message}</div>`);
  }
}

document.getElementById("btn-auto").addEventListener("click", async () => {
  const on = !document.getElementById("btn-auto").classList.contains("on");
  await fetch("/api/auto-trading", {method:"POST", body: JSON.stringify({on})});
  fetchState();
});
document.getElementById("btn-kill").addEventListener("click", async () => {
  await fetch("/api/kill/release", {method:"POST"});
  fetchState();
});
document.getElementById("btn-stop").addEventListener("click", async () => {
  await fetch("/api/emergency-stop", {method:"POST"});
  fetchState();
});

fetchState();
setInterval(fetchState, REFRESH_SEC * 1000);
</script>
</body>
</html>
"""


class _Handler(BaseHTTPRequestHandler):
    state: DashboardState = None  # type: ignore
    refresh_seconds: int = 5

    # Silence stdlib noise — we already have loguru
    def log_message(self, format, *args):  # noqa: ARG002
        return

    def do_GET(self):  # noqa: N802
        if self.path == "/" or self.path == "/index.html":
            body = HTML.replace("REFRESH_PLACEHOLDER", str(self.refresh_seconds)).encode()
            self._respond(200, body, "text/html; charset=utf-8")
            return
        if self.path == "/api/state":
            body = json.dumps(self.state.json()).encode()
            self._respond(200, body, "application/json")
            return
        self._respond(404, b"not found", "text/plain")

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            payload = json.loads(raw.decode() or "{}")
        except Exception:
            payload = {}

        if self.path == "/api/auto-trading":
            on = bool(payload.get("on"))
            new_state = self.state.set_auto_trading(on)
            logger.info(f"dashboard: auto-trading -> {new_state}")
            self.state.log_event("dashboard", f"auto-trading toggled to {'ON' if new_state else 'OFF'}")
            self._respond(200, json.dumps({"auto_trading_on": new_state}).encode(), "application/json")
            return
        if self.path == "/api/kill/release":
            self.state.request_kill_release()
            self.state.log_event("dashboard", "kill-switch release requested")
            self._respond(200, b"{}", "application/json")
            return
        if self.path == "/api/emergency-stop":
            self.state.emergency_stop()
            self.state.log_event("dashboard", "EMERGENCY STOP triggered")
            self._respond(200, b"{}", "application/json")
            return
        self._respond(404, b"not found", "text/plain")

    def _respond(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)


def start_dashboard(state: DashboardState, cfg) -> ThreadingHTTPServer:
    dcfg = cfg.raw.get("dashboard") or {}
    host = dcfg.get("host", "127.0.0.1")
    port = int(dcfg.get("port", 8080))
    refresh = int(dcfg.get("refresh_seconds", 5))
    _Handler.state = state
    _Handler.refresh_seconds = refresh

    server = ThreadingHTTPServer((host, port), _Handler)
    thread = threading.Thread(target=server.serve_forever, name="tk-dashboard", daemon=True)
    thread.start()
    logger.info(f"dashboard listening on http://{host}:{port}/")
    return server
