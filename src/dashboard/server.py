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
<html lang="de">
<head>
<meta charset="utf-8"/>
<title>Trading-KI · Wende-Radar</title>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<style>
/* Strict black/white theme — user requested. */
:root {
  --bg:#ffffff;
  --panel:#ffffff;
  --panel-alt:#f5f5f5;
  --border:#000000;
  --border-soft:#c8c8c8;
  --fg:#000000;
  --muted:#5c5c5c;
  --accent:#000000;
  --inverse-bg:#000000;
  --inverse-fg:#ffffff;
}
* { box-sizing: border-box; }
html, body { margin:0; padding:0; }
body {
  font-family: -apple-system, "SF Pro Text", "Helvetica Neue", Segoe UI, Roboto, sans-serif;
  background:var(--bg); color:var(--fg);
  -webkit-font-smoothing: antialiased;
}
header {
  padding:18px 24px; border-bottom:2px solid var(--border);
  display:flex; align-items:center; justify-content:space-between; gap:16px; flex-wrap:wrap;
}
h1 { margin:0; font-size:20px; font-weight:700; letter-spacing:0.06em; text-transform:uppercase; }
h1 .sub { font-weight:400; letter-spacing:0.04em; text-transform:none; color:var(--muted); font-size:13px; margin-left:8px; }
.tag {
  display:inline-block; padding:2px 8px; border:1px solid var(--border);
  font-size:11px; margin-left:8px; text-transform:uppercase; letter-spacing:0.08em;
}
.tag.paper { background:var(--inverse-bg); color:var(--inverse-fg); }
.tag.demo  { background:var(--inverse-bg); color:var(--inverse-fg); }
.tag.live  { background:var(--inverse-bg); color:var(--inverse-fg); }
.grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(260px,1fr)); gap:14px; padding:16px 24px; }
.card {
  background:var(--panel); border:1px solid var(--border); border-radius:0;
  padding:14px 16px;
}
.card h2 {
  margin:0 0 10px; font-size:11px; font-weight:600;
  text-transform:uppercase; letter-spacing:0.14em; color:var(--muted);
}
.kpi { display:flex; align-items:baseline; gap:8px; }
.kpi .num { font-size:26px; font-weight:700; font-variant-numeric: tabular-nums; }
.kpi .sub { color:var(--muted); font-size:12px; }
.up   { color:#000; font-weight:700; }
.down { color:#000; font-weight:700; text-decoration: underline; }
.warn { color:#000; font-weight:700; font-style: italic; }
button {
  padding:8px 12px; border-radius:0; border:1px solid var(--border);
  background:var(--bg); color:var(--fg); cursor:pointer; letter-spacing:0.04em;
  font-weight:600; text-transform:uppercase; font-size:12px;
}
button:hover { background:var(--panel-alt); }
button.on { background:var(--inverse-bg); color:var(--inverse-fg); }
button.danger { background:var(--inverse-bg); color:var(--inverse-fg); border-color:var(--inverse-bg); }
button.warn { background:var(--panel-alt); }
.controls { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
.table { width:100%; border-collapse:collapse; }
.table th, .table td {
  text-align:left; padding:8px 10px; border-bottom:1px solid var(--border-soft);
  font-size:13px; font-variant-numeric: tabular-nums;
}
.table th {
  color:var(--muted); font-weight:600; text-transform:uppercase;
  font-size:10px; letter-spacing:0.12em; border-bottom:1.5px solid var(--border);
}
.badge {
  display:inline-block; padding:2px 6px; border:1px solid var(--border);
  border-radius:0; font-size:10px; text-transform:uppercase; letter-spacing:0.08em;
  background:var(--bg); color:var(--fg);
}
.badge.filled  { background:var(--inverse-bg); color:var(--inverse-fg); }
.badge.trend         { background:var(--inverse-bg); color:var(--inverse-fg); }
.badge.range         { background:var(--panel-alt); color:var(--fg); }
.badge.against_grain { background:var(--bg); color:var(--fg); border-style: dashed; }
.badge.unknown       { background:var(--panel-alt); color:var(--muted); }
.badge.long   { background:var(--inverse-bg); color:var(--inverse-fg); }
.badge.short  { background:var(--bg); color:var(--fg); border-width:2px; }
.badge.bullish{ background:var(--inverse-bg); color:var(--inverse-fg); }
.badge.bearish{ background:var(--bg); color:var(--fg); border-width:2px; text-decoration: underline; }
.small { font-size:11px; color:var(--muted); }
.log {
  max-height:360px; overflow-y:auto; font-family:ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size:12px;
}
.log div { padding:3px 0; border-bottom:1px dashed var(--border-soft); }
.footer { padding:16px 24px; color:var(--muted); font-size:12px; border-top:1px solid var(--border-soft); }
.wende-card {
  border:2px solid var(--border); padding:16px; background:var(--bg);
}
.wende-card.bullish { background:var(--inverse-bg); color:var(--inverse-fg); }
.wende-card.bearish { background:var(--bg); border-width:3px; border-style: double; }
.wende-card .sym { font-size:20px; font-weight:700; letter-spacing:0.04em; }
.wende-card .conf { font-size:14px; font-variant-numeric: tabular-nums; }
.wende-card .pats { font-size:12px; margin-top:6px; opacity:0.85; }
.wende-card .row { display:flex; justify-content:space-between; align-items:baseline; gap:8px; }
.section-title {
  padding:16px 24px 0; font-size:11px; text-transform:uppercase;
  letter-spacing:0.16em; color:var(--muted); font-weight:600;
}
</style>
</head>
<body>
<header>
  <div>
    <h1>Trading-KI <span class="sub">Wende-Radar · 1H · Gold + Major FX</span> <span id="mode-tag" class="tag paper">paper</span></h1>
    <div class="small">Letztes Update <span id="now"></span> · Gestartet <span id="started_at"></span></div>
  </div>
  <div class="controls">
    <button id="btn-auto">Auto-Trading: AUS</button>
    <button id="btn-kill" class="warn">Kill-Switch aufheben</button>
    <button id="btn-stop" class="danger">NOT-STOPP</button>
  </div>
</header>

<div class="grid">
  <div class="card">
    <h2>Equity</h2>
    <div class="kpi"><span class="num" id="equity">–</span><span class="sub">USD</span></div>
    <div class="small">Tages-PnL <span id="day_pnl"></span> · Wochen-PnL <span id="week_pnl"></span></div>
  </div>
  <div class="card">
    <h2>Positionen</h2>
    <div class="kpi"><span class="num" id="open_positions">–</span><span class="sub">offen</span></div>
    <div class="small">Trades heute <span id="trades_today"></span></div>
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

<div class="section-title">Wende-Radar (1H)</div>
<div class="grid" id="reversal-grid"></div>

<div class="grid">
  <div class="card" style="grid-column: 1 / -1;">
    <h2>Chart-Read je Symbol</h2>
    <table class="table">
      <thead>
        <tr>
          <th>Symbol</th><th>Regime</th><th>Dir</th><th>Konf</th>
          <th>Preis</th><th>Entry</th><th>SL</th><th>TP</th><th>R:R</th>
          <th>Wende</th><th>Aktualisiert</th>
        </tr>
      </thead>
      <tbody id="symbols"></tbody>
    </table>
  </div>
</div>

<div class="grid">
  <div class="card">
    <h2>Signal-Feed</h2>
    <div class="log" id="signals"></div>
  </div>
  <div class="card">
    <h2>Ereignis-Log</h2>
    <div class="log" id="events"></div>
  </div>
</div>

<div class="footer">Trading-KI · TradingView-MCP · 1H Chart-Analyzer · Refresh alle <span id="refresh-secs">REFRESH_PLACEHOLDER</span> s · Wenden werden per E-Mail gepusht.</div>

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
      ? "ECHTE Orders werden gesendet." : "Nur Signale – alle 4 Schlüssel müssen an sein.";

  const btnAuto = document.getElementById("btn-auto");
  btnAuto.className = s.auto_trading_on ? "on" : "";
  btnAuto.textContent = "Auto-Trading: " + (s.auto_trading_on ? "AN" : "AUS");

  const rows = Object.values(s.symbols).sort((a,b) => a.symbol.localeCompare(b.symbol));

  // Reversal cards (only symbols with an active reversal read)
  const revEl = document.getElementById("reversal-grid");
  revEl.innerHTML = "";
  const revs = rows.filter(c => c.reversal_direction);
  if (revs.length === 0) {
    revEl.insertAdjacentHTML("beforeend",
      `<div class="card"><h2>Wende-Signale</h2><div class="small">Aktuell keine Wende erkannt.</div></div>`);
  } else {
    for (const c of revs) {
      const arrow = c.reversal_direction === "bullish" ? "↑" : "↓";
      const pats = (c.reversal_patterns || []).slice(0, 3).join(" · ") || "?";
      revEl.insertAdjacentHTML("beforeend", `
        <div class="wende-card ${c.reversal_direction}">
          <div class="row">
            <span class="sym">${c.symbol} ${arrow}</span>
            <span class="conf">${fmtNum(c.reversal_confidence*100, 0)}%</span>
          </div>
          <div class="row" style="margin-top:6px;">
            <span class="small" style="opacity:0.85;">${c.reversal_direction.toUpperCase()}</span>
            <span class="small" style="opacity:0.85;">${fmtNum(c.price, 4)}</span>
          </div>
          <div class="pats">${pats}</div>
        </div>
      `);
    }
  }

  const symsEl = document.getElementById("symbols");
  symsEl.innerHTML = "";
  for (const c of rows) {
    const dirBadge = c.direction ? `<span class="badge ${c.direction}">${c.direction}</span>` : "<span class='small'>—</span>";
    const revBadge = c.reversal_direction
      ? `<span class="badge ${c.reversal_direction}">${c.reversal_direction} · ${fmtNum(c.reversal_confidence*100,0)}%</span>`
      : "<span class='small'>—</span>";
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
        <td>${revBadge}</td>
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
