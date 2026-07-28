"""Lightweight browser dashboard — stdlib only.

Serves an HTML shell that polls ``/api/state`` every N seconds and renders a
structured single-page dashboard. Endpoints:

    GET  /                    HTML shell
    GET  /api/state           full state snapshot
    POST /api/auto-trading    {"on": true|false}
    POST /api/kill/release
    POST /api/emergency-stop
    POST /api/notify/test     trigger a Pushover test push
    POST /api/mt5/ping        refresh MT5 broker status
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from loguru import logger

from .state import DashboardState


HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>Trading-KI · FX + Gold · M15</title>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<style>
:root {
  --bg:#0B0D10; --panel:#14171C; --raised:#1D2128; --border:#2A2F38;
  --border-soft:#242932; --fg:#E8EBF1; --muted:#8B93A1; --dim:#5A6272;
  --signal:#F0B429; --long:#3EC28F; --short:#E4573C;
  --warn:#E5A02F; --alert:#D63447;
  --long-bg:rgba(62,194,143,0.10); --short-bg:rgba(228,87,60,0.10);
  --mono:ui-monospace,"SF Mono","JetBrains Mono","IBM Plex Mono",Menlo,Consolas,monospace;
  --sans:-apple-system,BlinkMacSystemFont,"Segoe UI",Inter,system-ui,sans-serif;
}
*,*::before,*::after { box-sizing:border-box; }
body { margin:0; background:var(--bg); color:var(--fg); font-family:var(--sans); font-size:14px; line-height:1.5; -webkit-font-smoothing:antialiased; }
.mono, .num { font-family:var(--mono); font-variant-numeric:tabular-nums; letter-spacing:-0.01em; }
h1 { margin:0; font-size:15px; font-weight:600; letter-spacing:-0.01em; }
h2 { margin:0; font-size:11px; text-transform:uppercase; letter-spacing:0.14em; color:var(--muted); font-weight:500; }
button { font:inherit; cursor:pointer; border:1px solid var(--border); background:var(--raised); color:var(--fg); padding:8px 12px; border-radius:3px; transition:background 0.12s; }
button:hover { background:#242932; }
button:focus-visible { outline:2px solid var(--signal); outline-offset:2px; }
.eyebrow { font-size:10.5px; letter-spacing:0.14em; text-transform:uppercase; color:var(--muted); font-weight:500; }

.topbar { display:flex; align-items:center; justify-content:space-between; gap:24px; padding:14px 22px; border-bottom:1px solid var(--border); background:var(--panel); position:sticky; top:0; z-index:20; }
.brand { display:flex; align-items:center; gap:12px; }
.brand-mark { width:28px; height:28px; border-radius:6px; background:linear-gradient(135deg,var(--signal) 0%,#C99219 100%); display:grid; place-items:center; color:#0B0D10; font-weight:700; font-family:var(--mono); font-size:13px; }
.brand-name strong { display:block; font-size:14px; font-weight:600; }
.brand-name span { display:block; font-size:10.5px; letter-spacing:0.14em; text-transform:uppercase; color:var(--muted); }
.session { display:flex; align-items:center; gap:14px; }
.session-dot { width:7px; height:7px; border-radius:50%; background:var(--long); box-shadow:0 0 8px var(--long); animation:pulse 2.4s infinite ease-in-out; }
@keyframes pulse { 0%,100%{opacity:1;} 50%{opacity:0.35;} }
.session .now { font-family:var(--mono); font-size:12px; color:var(--muted); }
.session-pill { display:inline-flex; align-items:center; gap:6px; padding:4px 10px; border-radius:12px; font-family:var(--mono); font-size:10.5px; letter-spacing:0.06em; text-transform:uppercase; border:1px solid var(--border); }
.session-pill[data-open="true"] { background:rgba(62,194,143,0.14); color:var(--long); border-color:rgba(62,194,143,0.35); }
.session-pill[data-open="false"] { background:rgba(228,87,60,0.10); color:var(--short); border-color:rgba(228,87,60,0.30); }
.session-pill::before { content:""; width:6px; height:6px; border-radius:50%; background:currentColor; }
.tag { display:inline-block; padding:2px 8px; border-radius:2px; font-size:11px; margin-left:8px; text-transform:uppercase; letter-spacing:0.08em; font-family:var(--mono); }
.tag.paper { background:rgba(62,194,143,0.15); color:var(--long); }
.tag.live  { background:rgba(214,52,71,0.20); color:var(--alert); }
.tag.demo  { background:rgba(240,180,41,0.15); color:var(--signal); }

/* ── Today's Focus (top pick) ─────────────────────────────────── */
.hero { display:grid; grid-template-columns:1.4fr 1fr 1fr; gap:1px; background:var(--border); border-bottom:1px solid var(--border); }
.hero > div { background:var(--panel); padding:16px 22px; }
.hero .label { font-size:10.5px; letter-spacing:0.14em; text-transform:uppercase; color:var(--muted); margin-bottom:6px; }
.hero .pick-line { display:flex; align-items:baseline; gap:12px; }
.hero .pick-name { font-family:var(--mono); font-size:24px; font-weight:600; letter-spacing:-0.02em; }
.hero .pick-dir { font-family:var(--mono); font-size:14px; padding:3px 8px; border-radius:3px; text-transform:uppercase; letter-spacing:0.08em; }
.hero .pick-dir.long { background:var(--long-bg); color:var(--long); }
.hero .pick-dir.short { background:var(--short-bg); color:var(--short); }
.hero .pick-dir.wait { background:var(--raised); color:var(--muted); }
.hero .grade-pill { display:inline-flex; align-items:center; gap:6px; padding:4px 10px; border-radius:12px; font-family:var(--mono); font-size:11px; letter-spacing:0.08em; text-transform:uppercase; border:1px solid var(--border); }
.hero .grade-pill[data-grade="A"] { background:rgba(240,180,41,0.18); color:var(--signal); border-color:var(--signal); }
.hero .grade-pill[data-grade="B"] { background:rgba(62,194,143,0.14); color:var(--long); border-color:rgba(62,194,143,0.35); }
.hero .grade-pill[data-grade="C"] { background:rgba(229,160,47,0.14); color:var(--warn); border-color:rgba(229,160,47,0.35); }
.hero .grade-pill[data-grade="D"] { background:rgba(228,87,60,0.10); color:var(--short); border-color:rgba(228,87,60,0.30); }
.hero .plan { display:grid; grid-template-columns:repeat(4,1fr); gap:12px; margin-top:12px; }
.hero .plan .k { font-size:10px; letter-spacing:0.14em; text-transform:uppercase; color:var(--dim); }
.hero .plan .v { font-family:var(--mono); font-size:15px; font-weight:500; margin-top:2px; }
.hero .plan .v.sl { color:var(--short); } .hero .plan .v.tp { color:var(--long); }
.hero .reasons { display:flex; flex-wrap:wrap; gap:6px; margin-top:12px; }
.hero .reasons span { padding:3px 8px; font-family:var(--mono); font-size:10.5px; color:var(--muted); background:var(--raised); border:1px solid var(--border-soft); border-radius:2px; }

.hero-mini { padding:16px 22px; display:flex; flex-direction:column; gap:8px; }
.hero-mini .status-row { display:flex; align-items:center; justify-content:space-between; }
.hero-mini h3 { margin:0; font-size:11px; text-transform:uppercase; letter-spacing:0.14em; color:var(--muted); font-weight:500; }
.hero-mini .big { font-family:var(--mono); font-size:20px; font-weight:600; }
.hero-mini .sub { font-size:11px; color:var(--dim); font-family:var(--mono); }
.hero-mini .status-dot { width:8px; height:8px; border-radius:50%; display:inline-block; margin-right:6px; }
.hero-mini .status-dot.up { background:var(--long); box-shadow:0 0 6px var(--long); }
.hero-mini .status-dot.warn { background:var(--warn); box-shadow:0 0 6px var(--warn); }
.hero-mini .status-dot.down { background:var(--short); box-shadow:0 0 6px var(--short); }
.hero-mini .status-dot.dim { background:var(--dim); }
.hero-mini .btn-row { display:flex; gap:6px; margin-top:8px; }
.hero-mini .btn-row button { padding:5px 10px; font-size:11px; }

@media (max-width: 980px) { .hero { grid-template-columns:1fr; } }

/* ── KPIs ─────────────────────────────────────────────────────── */
.capital-strip { display:grid; grid-template-columns:2fr 1fr; gap:1px; background:var(--border); border-bottom:1px solid var(--border); }
.capital-strip > .cap-block { background:var(--panel); padding:14px 22px; display:flex; flex-direction:column; gap:6px; }
.cap-block .lbl { font-size:10.5px; letter-spacing:0.14em; text-transform:uppercase; color:var(--muted); font-weight:500; }
.cap-block .input-row { display:flex; gap:8px; align-items:center; flex-wrap:wrap; }
.cap-block input, .cap-block select { font:inherit; font-family:var(--mono); font-size:16px; padding:8px 10px; border:1px solid var(--border); background:var(--raised); color:var(--fg); border-radius:3px; min-width:140px; }
.cap-block input:focus, .cap-block select:focus { outline:2px solid var(--signal); outline-offset:1px; }
.cap-block .cap-hint { font-size:11px; color:var(--dim); font-family:var(--mono); }
.cap-summary { justify-content:center; gap:8px; }
.cap-summary > div { display:flex; justify-content:space-between; align-items:baseline; }
.cap-summary .cap-k { font-size:10.5px; letter-spacing:0.14em; text-transform:uppercase; color:var(--muted); }
.cap-summary .cap-v { font-family:var(--mono); font-size:18px; font-weight:500; color:var(--signal); }
@media (max-width: 900px) { .capital-strip { grid-template-columns:1fr; } }

.kpis { display:grid; grid-template-columns:1.2fr 1fr 1fr 0.9fr 0.9fr 1.1fr; border-bottom:1px solid var(--border); background:var(--panel); }
.kpi { padding:14px 18px; border-right:1px solid var(--border); }
.kpi:last-child { border-right:none; }
.kpi .label { font-size:10.5px; letter-spacing:0.14em; text-transform:uppercase; color:var(--muted); margin-bottom:6px; }
.kpi .val { font-family:var(--mono); font-size:22px; font-weight:500; letter-spacing:-0.02em; }
.kpi .sub { font-size:11px; color:var(--dim); font-family:var(--mono); margin-top:3px; }
.val.up { color:var(--long); } .val.down { color:var(--short); }
.val.warn { color:var(--warn); } .val.alert { color:var(--alert); }
@media (max-width: 900px) { .kpis { grid-template-columns:repeat(3,1fr); } .kpi:nth-child(3n) { border-right:none; } }

/* ── Layout ────────────────────────────────────────────────────── */
.body { display:grid; grid-template-columns:minmax(0,1fr) 340px; gap:20px; padding:20px 22px; }
@media (max-width: 1080px) { .body { grid-template-columns:1fr; } }
.stack { display:flex; flex-direction:column; gap:20px; min-width:0; }
.panel { background:var(--panel); border:1px solid var(--border); border-radius:4px; }
.panel-head { padding:11px 16px; border-bottom:1px solid var(--border); display:flex; align-items:center; justify-content:space-between; }

/* ── Symbol grid ──────────────────────────────────────────────── */
.symbols { display:grid; grid-template-columns:repeat(auto-fill,minmax(320px,1fr)); gap:12px; padding:12px; }
.sym { border:1px solid var(--border); background:var(--raised); border-radius:3px; padding:14px; display:flex; flex-direction:column; gap:10px; cursor:pointer; transition:border-color 0.12s, transform 0.06s; position:relative; }
.sym:hover { border-color:var(--border-soft); }
.sym:active { transform:translateY(1px); }
.sym.long-bias { border-left:3px solid var(--long); padding-left:11px; }
.sym.short-bias { border-left:3px solid var(--short); padding-left:11px; }
.sym.wait-bias { border-left:3px solid #3B424E; padding-left:11px; }
.sym[data-grade="A"] { border-color:var(--signal); }
.sym-grade { position:absolute; top:10px; right:12px; font-family:var(--mono); font-size:11px; font-weight:600; padding:1px 6px; border-radius:2px; letter-spacing:0.06em; }
.sym-grade[data-grade="A"] { background:var(--signal); color:#0B0D10; }
.sym-grade[data-grade="B"] { background:rgba(62,194,143,0.20); color:var(--long); }
.sym-grade[data-grade="C"] { background:rgba(229,160,47,0.20); color:var(--warn); }
.sym-grade[data-grade="D"] { background:rgba(228,87,60,0.14); color:var(--short); }

.sym-head { display:flex; align-items:center; justify-content:space-between; padding-right:28px; }
.sym-name { font-family:var(--mono); font-size:15px; font-weight:600; }
.sym-price { font-family:var(--mono); font-size:15px; font-weight:500; }
.sym-price.up { color:var(--long); } .sym-price.down { color:var(--short); }
.sym-change { font-family:var(--mono); font-size:11px; color:var(--muted); }
.sym-change.up { color:var(--long); } .sym-change.down { color:var(--short); }
.chips { display:flex; flex-wrap:wrap; gap:6px; }
.chip { display:inline-flex; align-items:center; gap:4px; padding:3px 8px; font-size:10.5px; letter-spacing:0.06em; text-transform:uppercase; border-radius:2px; font-family:var(--mono); font-weight:500; background:#181C22; color:var(--muted); border:1px solid var(--border-soft); }
.chip.trend { background:rgba(240,180,41,0.14); color:var(--signal); border-color:rgba(240,180,41,0.30); }
.chip.range { background:#181C22; color:#B4BBC8; }
.chip.against_grain { background:rgba(228,87,60,0.10); color:var(--short); border-color:rgba(228,87,60,0.25); }
.chip.unknown { opacity:0.6; }
.chip.long { background:var(--long-bg); color:var(--long); border-color:rgba(62,194,143,0.30); }
.chip.short { background:var(--short-bg); color:var(--short); border-color:rgba(228,87,60,0.30); }
.spark { display:block; width:100%; height:40px; }
.plan { display:grid; grid-template-columns:repeat(4,1fr); gap:6px; padding:8px 0; border-top:1px dashed var(--border-soft); border-bottom:1px dashed var(--border-soft); }
.plan div { display:flex; flex-direction:column; gap:2px; }
.plan .lbl { font-size:9.5px; letter-spacing:0.14em; text-transform:uppercase; color:var(--dim); }
.plan .v { font-family:var(--mono); font-size:12px; }
.plan .v.sl { color:var(--short); } .plan .v.tp { color:var(--long); }
.conf { display:flex; align-items:center; gap:10px; font-size:11px; color:var(--muted); }
.conf .bar { flex:1; height:5px; background:#181C22; border-radius:2px; border:1px solid var(--border-soft); overflow:hidden; }
.conf .fill { height:100%; background:var(--signal); transition:width 0.4s; }
.conf .fill.long { background:var(--long); } .conf .fill.short { background:var(--short); } .conf .fill.dim { background:#3B424E; }
.tf-strip { display:flex; gap:4px; align-items:center; }
.tf-strip .lbl { font-size:9.5px; letter-spacing:0.14em; text-transform:uppercase; color:var(--dim); margin-right:4px; }
.tf-cell { font-family:var(--mono); font-size:9.5px; padding:2px 5px; border-radius:2px; background:#181C22; border:1px solid var(--border-soft); color:var(--muted); min-width:26px; text-align:center; }
.tf-cell.bullish { color:var(--long); border-color:rgba(62,194,143,0.35); background:var(--long-bg); }
.tf-cell.bearish { color:var(--short); border-color:rgba(228,87,60,0.35); background:var(--short-bg); }

/* ── Live-Reversal-Analyse-Block in each card ────────────── */
.rev { display:flex; flex-direction:column; gap:6px; padding:8px 10px; border-radius:3px; background:var(--panel-2, #181C22); border-left:3px solid var(--dim); }
.rev.expect_up { border-left-color:var(--long); background:rgba(62,194,143,0.06); }
.rev.expect_down { border-left-color:var(--short); background:rgba(228,87,60,0.06); }
.rev.continue_up { border-left-color:var(--long); }
.rev.continue_down { border-left-color:var(--short); }
.rev.wait { border-left-color:var(--dim); }
.rev-head { display:flex; align-items:center; gap:8px; font-family:var(--mono); font-size:11px; text-transform:uppercase; letter-spacing:0.08em; font-weight:600; }
.rev-head .light { width:10px; height:10px; border-radius:50%; background:var(--dim); }
.rev.expect_up .rev-head .light { background:var(--long); box-shadow:0 0 6px var(--long); }
.rev.expect_down .rev-head .light { background:var(--short); box-shadow:0 0 6px var(--short); }
.rev.continue_up .rev-head .light { background:var(--long); opacity:0.6; }
.rev.continue_down .rev-head .light { background:var(--short); opacity:0.6; }
.rev.wait .rev-head .light { background:var(--warn); opacity:0.7; }
.rev-note { font-size:11.5px; color:var(--fg); line-height:1.4; }
.rev-order { display:flex; gap:8px; flex-wrap:wrap; align-items:center; font-family:var(--mono); font-size:11px; }
.rev-order .ot { padding:2px 7px; border-radius:2px; font-weight:600; letter-spacing:0.06em; text-transform:uppercase; }
.rev-order .ot.buy_market, .rev-order .ot.buy_limit { background:var(--long-bg); color:var(--long); border:1px solid rgba(62,194,143,0.35); }
.rev-order .ot.sell_market, .rev-order .ot.sell_limit { background:var(--short-bg); color:var(--short); border:1px solid rgba(228,87,60,0.35); }
.rev-order .ot.wait { background:var(--raised); color:var(--muted); border:1px solid var(--border-soft); }
.rev-order .k { color:var(--dim); font-size:9.5px; letter-spacing:0.10em; text-transform:uppercase; margin-right:2px; }
.rev-order .v.sl { color:var(--short); }
.rev-order .v.tp { color:var(--long); }

/* ── Controls (right column) ──────────────────────────────────── */
.controls { display:grid; grid-template-columns:1fr; gap:10px; padding:16px; }
.ctl { display:flex; align-items:center; justify-content:space-between; padding:12px 14px; border:1px solid var(--border); background:var(--raised); border-radius:3px; }
.ctl-name { font-size:12.5px; font-weight:600; }
.ctl-desc { font-size:11px; color:var(--muted); margin-top:2px; }
.switch { width:44px; height:24px; border-radius:12px; background:#181C22; border:1px solid var(--border); position:relative; cursor:pointer; }
.switch::after { content:""; position:absolute; top:2px; left:2px; width:18px; height:18px; border-radius:50%; background:var(--fg); transition:left 0.15s, background 0.15s; }
.switch[data-on="true"] { background:var(--signal); border-color:var(--signal); }
.switch[data-on="true"]::after { left:22px; background:#0B0D10; }
.btn-danger { background:var(--alert); color:#FFF; border-color:var(--alert); font-weight:600; }
.btn-warn { background:var(--warn); color:#0B0D10; border-color:var(--warn); font-weight:600; }

.feed { max-height:420px; overflow:auto; }
.feed-row { padding:10px 14px; border-bottom:1px solid var(--border-soft); font-family:var(--mono); font-size:11.5px; display:flex; flex-direction:column; gap:3px; }
.feed-row .time { color:var(--dim); font-size:10px; }
.feed-row.long .msg strong { color:var(--long); }
.feed-row.short .msg strong { color:var(--short); }
.feed-row.warn .msg { color:var(--warn); }
.feed-row.alert .msg { color:var(--alert); }

/* ── Detail overlay ───────────────────────────────────────────── */
.overlay { position:fixed; inset:0; background:rgba(11,13,16,0.88); display:none; z-index:50; align-items:center; justify-content:center; padding:24px; }
.overlay[data-open="true"] { display:flex; }
.overlay-card { width:min(980px, 100%); max-height:90vh; overflow:auto; background:var(--panel); border:1px solid var(--border); border-radius:6px; }
.overlay-head { display:flex; align-items:center; justify-content:space-between; padding:14px 18px; border-bottom:1px solid var(--border); }
.overlay-title { display:flex; align-items:baseline; gap:12px; }
.overlay-title .name { font-family:var(--mono); font-size:20px; font-weight:600; }
.overlay-title .px { font-family:var(--mono); font-size:16px; color:var(--muted); }
.overlay-title .chg { font-family:var(--mono); font-size:13px; }
.overlay-title .chg.up { color:var(--long); } .overlay-title .chg.down { color:var(--short); }
.overlay-body { padding:18px; }
.detail-chart { width:100%; height:340px; display:block; background:#0B0D10; border:1px solid var(--border-soft); border-radius:3px; }
.overlay-meta { display:grid; grid-template-columns:repeat(4,1fr); gap:12px; margin-top:16px; }
.overlay-meta > div { padding:10px 12px; background:var(--raised); border:1px solid var(--border-soft); border-radius:3px; }
.overlay-meta .lbl { font-size:9.5px; letter-spacing:0.14em; text-transform:uppercase; color:var(--dim); }
.overlay-meta .v { font-family:var(--mono); font-size:14px; margin-top:2px; }
.overlay-legend { display:flex; gap:12px; margin-top:10px; font-family:var(--mono); font-size:11px; color:var(--muted); flex-wrap:wrap; }
.overlay-legend span::before { content:""; display:inline-block; width:10px; height:2px; margin-right:6px; vertical-align:middle; }
.legend-entry::before { background:var(--signal); }
.legend-sl::before { background:var(--short); }
.legend-tp::before { background:var(--long); }

.footer { padding:14px 22px; border-top:1px solid var(--border); color:var(--dim); font-size:11.5px; background:var(--panel); padding-bottom:132px; }

/* ── Live-Trade-Leiste (fixed footer bar) ─────────────────── */
.livebar {
  position:fixed; left:0; right:0; bottom:0; z-index:30;
  background:linear-gradient(180deg, transparent 0%, var(--panel) 20%);
  border-top:1px solid var(--border);
  padding:10px 16px 12px;
  backdrop-filter:blur(8px);
}
.livebar-head {
  display:flex; align-items:center; justify-content:space-between;
  margin-bottom:8px;
}
.livebar-head h2 { margin:0; }
.livebar-head .meta { font-family:var(--mono); font-size:10.5px; color:var(--dim); letter-spacing:0.06em; }
.livebar-track {
  display:flex; gap:10px; overflow-x:auto; padding-bottom:6px;
  scrollbar-width:thin;
}
.livebar-track::-webkit-scrollbar { height:6px; }
.livebar-track::-webkit-scrollbar-thumb { background:var(--border); border-radius:3px; }
.trade-card {
  flex:0 0 320px; border:1px solid var(--border); background:var(--raised);
  border-radius:4px; padding:10px 12px; display:flex; flex-direction:column; gap:6px;
  border-left-width:3px;
}
.trade-card.long { border-left-color:var(--long); }
.trade-card.short { border-left-color:var(--short); }
.trade-card .head { display:flex; align-items:baseline; justify-content:space-between; }
.trade-card .name { font-family:var(--mono); font-size:14px; font-weight:600; }
.trade-card .dir { font-family:var(--mono); font-size:11px; padding:2px 7px; border-radius:2px; text-transform:uppercase; letter-spacing:0.06em; font-weight:600; }
.trade-card .dir.long { background:var(--long-bg); color:var(--long); }
.trade-card .dir.short { background:var(--short-bg); color:var(--short); }
.trade-card .row { display:flex; gap:10px; font-family:var(--mono); font-size:11.5px; font-variant-numeric:tabular-nums; flex-wrap:wrap; }
.trade-card .row .k { color:var(--dim); font-size:9.5px; text-transform:uppercase; letter-spacing:0.10em; margin-right:2px; }
.trade-card .row .v { color:var(--fg); }
.trade-card .row .v.sl { color:var(--short); }
.trade-card .row .v.tp { color:var(--long); }
.trade-card .time { font-family:var(--mono); font-size:10px; color:var(--dim); letter-spacing:0.06em; }
.trade-card .reason { font-family:var(--mono); font-size:11px; color:var(--muted); line-height:1.35; }
.trade-card .badge {
  display:inline-block; padding:1px 6px; font-family:var(--mono);
  font-size:9.5px; letter-spacing:0.08em; text-transform:uppercase;
  background:rgba(240,180,41,0.18); color:var(--signal);
  border:1px solid rgba(240,180,41,0.35); border-radius:2px;
}
.livebar-empty {
  padding:14px 16px; text-align:center; color:var(--dim); font-family:var(--sans);
  font-size:12px;
}

.feed::-webkit-scrollbar, .overlay-card::-webkit-scrollbar { width:8px; }
.feed::-webkit-scrollbar-thumb, .overlay-card::-webkit-scrollbar-thumb { background:var(--border); border-radius:4px; }
@media (prefers-reduced-motion: reduce) { * { animation:none !important; transition:none !important; } }
</style>
</head>
<body>

<header class="topbar">
  <div class="brand">
    <div class="brand-mark">TK</div>
    <div class="brand-name">
      <strong>Trading-KI Console <span id="mode-tag" class="tag paper">paper</span></strong>
      <span>FX + Gold · M15 · TradingView MCP</span>
    </div>
  </div>
  <div class="session">
    <span class="session-pill" id="data-pill" data-open="true" title="Datenquelle"><span id="data-label">Live</span></span>
    <span class="session-pill" id="session-pill" data-open="true"><span id="session-label">London</span></span>
    <span class="session-dot"></span>
    <span class="now mono" id="now">–</span>
  </div>
</header>

<!-- ── Today's Focus ────────────────────────────────────────────── -->
<section class="hero">
  <div>
    <div class="label">Heute traden · Top-Pick</div>
    <div class="pick-line">
      <span class="pick-name mono" id="pick-name">–</span>
      <span class="pick-dir wait" id="pick-dir">wait</span>
      <span class="grade-pill" id="pick-grade" data-grade="D">Grade –</span>
      <span class="mono" style="color:var(--muted); font-size:12px;" id="pick-conf">conf –</span>
    </div>
    <div class="plan">
      <div><div class="k">Entry</div><div class="v" id="pick-entry">–</div></div>
      <div><div class="k">Stop-Loss</div><div class="v sl" id="pick-sl">–</div></div>
      <div><div class="k">Take-Profit</div><div class="v tp" id="pick-tp">–</div></div>
      <div><div class="k">R:R</div><div class="v" id="pick-rr">–</div></div>
    </div>
    <div class="reasons" id="pick-reasons"></div>
  </div>
  <div class="hero-mini">
    <h3>MT5-Broker</h3>
    <div class="status-row">
      <div><span class="status-dot" id="broker-dot"></span><span class="big" id="broker-status">–</span></div>
      <button id="btn-mt5-ping">Verbindung prüfen</button>
    </div>
    <div class="sub" id="broker-sub">–</div>
    <div class="sub" id="broker-balance">–</div>
  </div>
  <div class="hero-mini">
    <h3>Push-Nachrichten · Pushover</h3>
    <div class="status-row">
      <div><span class="status-dot" id="push-dot"></span><span class="big" id="push-status">–</span></div>
      <div class="btn-row"><button id="btn-test-push" class="btn-warn">Test-Push</button></div>
    </div>
    <div class="sub" id="push-last">–</div>
    <div class="sub" id="push-count">–</div>
  </div>
</section>

<!-- ── Kapital-Panel (nutzerdefiniert) ─────────────────────────── -->
<section class="capital-strip">
  <div class="cap-block">
    <label class="lbl">Dein Gesamtkapital · USD</label>
    <div class="input-row">
      <input type="number" id="cap-amount" min="100" step="100" placeholder="10 000" />
      <select id="cap-risk">
        <option value="0.5">0.5 % Risiko</option>
        <option value="1" selected>1.0 % Risiko</option>
        <option value="1.5">1.5 % Risiko</option>
        <option value="2">2.0 % Risiko (max)</option>
      </select>
      <button id="cap-save">Speichern</button>
    </div>
    <div class="cap-hint" id="cap-hint">Ohne Eingabe wird das Broker-Equity verwendet.</div>
  </div>
  <div class="cap-block cap-summary">
    <div><span class="cap-k">Max Verlust pro Trade</span><span class="cap-v" id="cap-max-loss">–</span></div>
    <div><span class="cap-k">Aktive Basis</span><span class="cap-v" id="cap-basis">Broker-Equity</span></div>
  </div>
</section>

<!-- ── KPIs ──────────────────────────────────────────────────────── -->
<section class="kpis">
  <div class="kpi"><div class="label">Equity · USD</div><div class="val num" id="equity">–</div><div class="sub" id="equity-sub"></div></div>
  <div class="kpi"><div class="label">Day PnL</div><div class="val num" id="day-pnl">–</div><div class="sub" id="day-pnl-sub"></div></div>
  <div class="kpi"><div class="label">Week PnL</div><div class="val num" id="week-pnl">–</div><div class="sub" id="week-pnl-sub"></div></div>
  <div class="kpi"><div class="label">Positions</div><div class="val num" id="positions">–</div><div class="sub" id="trades-today"></div></div>
  <div class="kpi"><div class="label">Kill Switch</div><div class="val num" id="kill">–</div><div class="sub" id="kill-reason"></div></div>
  <div class="kpi"><div class="label">Auto-Trading</div><div class="val num" id="auto-state">–</div><div class="sub" id="auto-hint"></div></div>
</section>

<main class="body">
  <div class="stack">
    <section class="panel">
      <div class="panel-head">
        <h2>Symbols · M15 · nach Grade sortiert</h2>
        <span class="eyebrow">Klick → Detail-Chart</span>
      </div>
      <div class="symbols" id="symbols"></div>
    </section>
  </div>
  <aside class="stack">
    <section class="panel">
      <div class="panel-head"><h2>Kontrollen</h2><span class="eyebrow">live</span></div>
      <div class="controls">
        <div class="ctl">
          <div><div class="ctl-name">Auto-Trading</div><div class="ctl-desc">Vierte Tür — nur wirksam wenn config.yaml + .env passen.</div></div>
          <div class="switch" data-on="false" id="switch-auto" role="switch" tabindex="0"></div>
        </div>
        <div class="ctl">
          <div><div class="ctl-name">Kill-Switch aufheben</div><div class="ctl-desc">Manueller Reset nach Tages-/Wochen-Loss-Limit.</div></div>
          <button id="btn-kill-release">Aufheben</button>
        </div>
        <div class="ctl">
          <div><div class="ctl-name">NOT-STOPP</div><div class="ctl-desc">Auto-Trading aus, Kill-Switch scharf.</div></div>
          <button class="btn-danger" id="btn-emergency">Stop</button>
        </div>
      </div>
    </section>
    <section class="panel">
      <div class="panel-head"><h2>Signal-Feed</h2><span class="eyebrow" id="signal-count">0</span></div>
      <div class="feed" id="signal-feed"></div>
    </section>
    <section class="panel">
      <div class="panel-head"><h2>Event-Log</h2></div>
      <div class="feed" id="event-feed"></div>
    </section>
  </aside>
</main>

<footer class="footer">
  Trading-KI · Datenquelle TradingView MCP + Yahoo (Intraday) · Refresh alle <span id="refresh-s">–</span>s
</footer>

<!-- Live-Trade-Leiste: fest unten, horizontal scrollbar -->
<section class="livebar" id="livebar">
  <div class="livebar-head">
    <h2>Live-Trades · zuletzt gefeuerte Signale</h2>
    <span class="meta"><span id="lb-count">0</span> Signale · Cooldown 60 min pro Symbol</span>
  </div>
  <div class="livebar-track" id="livebar-track"></div>
</section>

<div class="overlay" id="overlay" data-open="false">
  <div class="overlay-card">
    <div class="overlay-head">
      <div class="overlay-title">
        <span class="name" id="ov-name">–</span>
        <span class="px" id="ov-price">–</span>
        <span class="chg" id="ov-chg">–</span>
      </div>
      <button id="ov-close">Schließen</button>
    </div>
    <div class="overlay-body">
      <svg class="detail-chart" id="ov-chart" viewBox="0 0 900 340" preserveAspectRatio="none"></svg>
      <div class="overlay-legend">
        <span class="legend-entry">Entry</span>
        <span class="legend-sl">Stop-Loss</span>
        <span class="legend-tp">Take-Profit</span>
        <span id="ov-updated" style="margin-left:auto;">–</span>
      </div>
      <div class="overlay-meta">
        <div><div class="lbl">Regime</div><div class="v" id="ov-regime">–</div></div>
        <div><div class="lbl">Richtung</div><div class="v" id="ov-dir">–</div></div>
        <div><div class="lbl">Grade</div><div class="v" id="ov-grade">–</div></div>
        <div><div class="lbl">R:R</div><div class="v" id="ov-rr">–</div></div>
      </div>
    </div>
  </div>
</div>

<script>
const REFRESH_SEC = REFRESH_PLACEHOLDER;
document.getElementById("refresh-s").textContent = REFRESH_SEC;

let LAST_STATE = null;
let OPEN_DETAIL = null;

function fmt(v, digits=2) {
  if (v == null || isNaN(v)) return "–";
  return Number(v).toLocaleString(undefined, {minimumFractionDigits: digits, maximumFractionDigits: digits});
}
function cls(v) { return v > 0 ? "up" : v < 0 ? "down" : ""; }
function symbolDigits(sym) {
  if (sym === "XAUUSD") return 2;
  if (sym.endsWith("JPY")) return 3;
  return 5;
}

// ── Sparkline
function renderSparkline(svgEl, series, changePct) {
  svgEl.innerHTML = "";
  if (!series || series.length < 2) return;
  const w = svgEl.clientWidth || 300, h = 40, pad = 3;
  const xs = series.map(p => p[0]), ys = series.map(p => p[1]);
  const xMin = xs[0], xMax = xs[xs.length-1];
  const yMin = Math.min(...ys), yMax = Math.max(...ys);
  const xr = xMax - xMin || 1, yr = yMax - yMin || 1;
  const pts = series.map(p => {
    const x = pad + (p[0]-xMin)/xr * (w-2*pad);
    const y = h - pad - (p[1]-yMin)/yr * (h-2*pad);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  });
  const color = changePct == null ? "#8B93A1" : (changePct > 0 ? "#3EC28F" : changePct < 0 ? "#E4573C" : "#8B93A1");
  const fillC = changePct == null ? "rgba(139,147,161,0.10)" : (changePct > 0 ? "rgba(62,194,143,0.12)" : "rgba(228,87,60,0.12)");
  svgEl.setAttribute("viewBox", `0 0 ${w} ${h}`);
  const areaPath = `M ${pad},${h-pad} L ${pts.join(" L ")} L ${w-pad},${h-pad} Z`;
  const areaEl = document.createElementNS("http://www.w3.org/2000/svg","path");
  areaEl.setAttribute("d", areaPath); areaEl.setAttribute("fill", fillC);
  svgEl.appendChild(areaEl);
  const line = document.createElementNS("http://www.w3.org/2000/svg","polyline");
  line.setAttribute("fill","none"); line.setAttribute("stroke", color); line.setAttribute("stroke-width","1.4");
  line.setAttribute("points", pts.join(" ")); svgEl.appendChild(line);
  const last = pts[pts.length-1].split(",");
  const dot = document.createElementNS("http://www.w3.org/2000/svg","circle");
  dot.setAttribute("cx", last[0]); dot.setAttribute("cy", last[1]); dot.setAttribute("r","2.5");
  dot.setAttribute("fill", color); svgEl.appendChild(dot);
}

// ── Symbol cards — sorted by grade score DESC
function symCard(c) {
  const digits = symbolDigits(c.symbol);
  const dirCls = c.direction === "long" ? "long-bias" : c.direction === "short" ? "short-bias" : "wait-bias";
  const chgCls = c.day_change_pct == null ? "" : (c.day_change_pct > 0 ? "up" : c.day_change_pct < 0 ? "down" : "");
  const chgStr = c.day_change_pct == null ? "" : `${c.day_change_pct >= 0 ? "+" : ""}${fmt(c.day_change_pct, 2)}%`;
  const chipDir = c.direction ? `<span class="chip ${c.direction}">${c.direction}</span>` : `<span class="chip">wait</span>`;
  const grade = c.grade || "D";
  const plan = c.entry ? `
    <div class="plan">
      <div><div class="lbl">Entry</div><div class="v">${fmt(c.entry, digits)}</div></div>
      <div><div class="lbl">SL</div><div class="v sl">${fmt(c.stop_loss, digits)}</div></div>
      <div><div class="lbl">TP</div><div class="v tp">${fmt(c.take_profit, digits)}</div></div>
      <div><div class="lbl">R:R</div><div class="v">${fmt(c.rr, 2)}</div></div>
    </div>` : `<div class="plan"><div style="grid-column:1/-1; text-align:center; color:var(--dim); font-size:11px; padding:6px 0;">kein Setup — warte auf Konfluenz</div></div>`;
  const tfCells = ["1W","1D","4h","1h","15m"].map(tf => {
    const b = (c.tf_bias || {})[tf] || "";
    return `<span class="tf-cell ${b}">${tf}</span>`;
  }).join("");
  // Live-Reversal-Analyse-Block
  const rev = c.reversal_direction || "wait";
  const revLabel = { expect_up:"Umkehr nach oben", expect_down:"Umkehr nach unten", continue_up:"Aufwaerts weiter", continue_down:"Abwaerts weiter", wait:"Warten" }[rev] || "Warten";
  const so = c.suggested_order || {};
  let orderRow = `<span class="ot wait">WARTEN</span>`;
  if (so.type && so.type !== "wait") {
    const oType = so.type.replace("_"," ").toUpperCase();
    orderRow = `<span class="ot ${so.type}">${oType}</span>` +
      `<span><span class="k">@</span><span class="v">${fmt(so.price, digits)}</span></span>` +
      `<span><span class="k">SL</span><span class="v sl">${fmt(so.sl, digits)}</span></span>` +
      `<span><span class="k">TP</span><span class="v tp">${fmt(so.tp, digits)}</span></span>` +
      `<span><span class="k">R:R</span><span class="v">${fmt(so.rr, 2)}</span></span>`;
  }
  const revBlock = `
    <div class="rev ${rev}">
      <div class="rev-head"><span class="light"></span>${revLabel} · ${Math.round((c.reversal_score||0)*100)}%</div>
      <div class="rev-note">${c.reversal_note || "Analyse laeuft…"}</div>
      <div class="rev-order">${orderRow}</div>
    </div>`;
  return `
    <div class="sym ${dirCls}" data-symbol="${c.symbol}" data-grade="${grade}">
      <div class="sym-grade" data-grade="${grade}">${grade}</div>
      <div class="sym-head">
        <div class="sym-name">${c.symbol}</div>
        <div style="text-align:right;">
          <div class="sym-price">${fmt(c.price, digits)}</div>
          <div class="sym-change ${chgCls}">${chgStr}</div>
        </div>
      </div>
      <svg class="spark" data-symbol="${c.symbol}"></svg>
      <div class="chips"><span class="chip ${c.regime}">${(c.regime||"unknown").replace("_"," ")}</span>${chipDir}</div>
      ${revBlock}
      ${plan}
      <div class="conf"><span>conf</span><div class="bar"><div class="fill ${c.direction || 'dim'}" style="width:${Math.round((c.confidence||0)*100)}%"></div></div><span class="mono">${Math.round((c.confidence||0)*100)}%</span></div>
      <div class="tf-strip"><span class="lbl">MTF</span>${tfCells}</div>
    </div>`;
}

function renderSymbols(state) {
  const wrap = document.getElementById("symbols");
  const cards = Object.values(state.symbols).sort((a,b) => (b.grade_score || 0) - (a.grade_score || 0));
  wrap.innerHTML = cards.map(symCard).join("");
  wrap.querySelectorAll(".sym").forEach(el => {
    const sym = el.dataset.symbol;
    const card = state.symbols[sym];
    renderSparkline(el.querySelector(".spark"), card.intraday, card.day_change_pct);
    el.addEventListener("click", () => openDetail(sym));
  });
}

// ── Hero: Today's Focus
function renderHero(state) {
  const tp = state.top_pick;
  if (!tp) {
    document.getElementById("pick-name").textContent = "kein Kandidat";
    document.getElementById("pick-dir").textContent = "wait";
    document.getElementById("pick-dir").className = "pick-dir wait";
    document.getElementById("pick-grade").dataset.grade = "D";
    document.getElementById("pick-grade").textContent = "Grade –";
    document.getElementById("pick-conf").textContent = "conf –";
    document.getElementById("pick-entry").textContent = "–";
    document.getElementById("pick-sl").textContent = "–";
    document.getElementById("pick-tp").textContent = "–";
    document.getElementById("pick-rr").textContent = "–";
    document.getElementById("pick-reasons").innerHTML = `<span>Kein Setup mit Grade A/B — die KI wartet auf besseren Kontext.</span>`;
  } else {
    const d = symbolDigits(tp.symbol);
    document.getElementById("pick-name").textContent = tp.symbol;
    document.getElementById("pick-dir").textContent = tp.direction || "wait";
    document.getElementById("pick-dir").className = "pick-dir " + (tp.direction || "wait");
    document.getElementById("pick-grade").dataset.grade = tp.grade || "D";
    document.getElementById("pick-grade").textContent = "Grade " + (tp.grade || "–") + " · " + Math.round((tp.score || 0) * 100) + "%";
    document.getElementById("pick-conf").textContent = "conf " + Math.round((tp.confidence || 0) * 100) + "%";
    document.getElementById("pick-entry").textContent = fmt(tp.entry, d);
    document.getElementById("pick-sl").textContent = fmt(tp.stop_loss, d);
    document.getElementById("pick-tp").textContent = fmt(tp.take_profit, d);
    document.getElementById("pick-rr").textContent = tp.rr ? fmt(tp.rr, 2) : "–";
    document.getElementById("pick-reasons").innerHTML = (tp.reasons || []).map(r => `<span>${r}</span>`).join("");
  }

  // Broker card
  const b = state.broker || {};
  const bDot = document.getElementById("broker-dot");
  const bStatus = document.getElementById("broker-status");
  if (b.connected) {
    bDot.className = "status-dot up"; bStatus.textContent = b.kind === "mt5" ? "Verbunden" : "Paper";
  } else if (b.kind === "mt5") {
    bDot.className = "status-dot down"; bStatus.textContent = "Nicht verbunden";
  } else {
    bDot.className = "status-dot dim"; bStatus.textContent = "–";
  }
  document.getElementById("broker-sub").textContent = b.broker ? `${b.broker} · ${b.server || ""}` : (b.last_error || "kein Broker aktiv");
  document.getElementById("broker-balance").textContent = b.balance != null ? `Balance ${fmt(b.balance, 2)} ${b.currency || ""}` : "";

  // Notifier card
  const n = state.notifier || {};
  const pDot = document.getElementById("push-dot");
  const pStatus = document.getElementById("push-status");
  if (!n.configured) {
    pDot.className = "status-dot warn"; pStatus.textContent = "Nicht konfiguriert";
  } else if ((n.sends_failed || 0) > (n.sends_ok || 0) && (n.sends_failed || 0) > 0) {
    pDot.className = "status-dot down"; pStatus.textContent = "Fehler";
  } else {
    pDot.className = "status-dot up"; pStatus.textContent = "Bereit";
  }
  document.getElementById("push-last").textContent = n.last_send_title
    ? `Zuletzt: ${n.last_send_title} · ${n.last_send_at || ""}`
    : "Noch keine Nachricht versendet";
  document.getElementById("push-count").textContent = `${n.sends_ok || 0} OK · ${n.sends_failed || 0} Fehler${n.last_error ? " · " + n.last_error : ""}`;
}

// ── Detail overlay
function openDetail(sym) { OPEN_DETAIL = sym; document.getElementById("overlay").dataset.open = "true"; renderDetail(); }
function closeDetail() { OPEN_DETAIL = null; document.getElementById("overlay").dataset.open = "false"; }
document.getElementById("ov-close").addEventListener("click", closeDetail);
document.getElementById("overlay").addEventListener("click", e => { if (e.target.id === "overlay") closeDetail(); });
document.addEventListener("keydown", e => { if (e.key === "Escape") closeDetail(); });

function renderDetail() {
  if (!OPEN_DETAIL || !LAST_STATE) return;
  const c = LAST_STATE.symbols[OPEN_DETAIL];
  if (!c) return;
  const digits = symbolDigits(c.symbol);
  document.getElementById("ov-name").textContent = c.symbol;
  document.getElementById("ov-price").textContent = fmt(c.price, digits);
  const chg = document.getElementById("ov-chg");
  chg.textContent = c.day_change_pct == null ? "" : `${c.day_change_pct >= 0 ? "+" : ""}${fmt(c.day_change_pct, 2)}%`;
  chg.className = "chg " + (c.day_change_pct > 0 ? "up" : c.day_change_pct < 0 ? "down" : "");
  document.getElementById("ov-regime").textContent = (c.regime || "unknown").replace("_"," ");
  document.getElementById("ov-dir").textContent = c.direction || "—";
  document.getElementById("ov-grade").textContent = (c.grade || "–") + " · " + Math.round((c.grade_score || 0) * 100) + "%";
  document.getElementById("ov-rr").textContent = c.rr ? fmt(c.rr, 2) : "—";
  document.getElementById("ov-updated").textContent = "aktualisiert " + (c.updated_at || "—");
  renderDetailChart(c);
}
function renderDetailChart(c) {
  const svg = document.getElementById("ov-chart"); svg.innerHTML = "";
  const series = c.intraday || [];
  const w = 900, h = 340, pad = 44;
  svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
  for (let i = 1; i < 4; i++) {
    const y = pad + (h - 2*pad) * i / 4;
    const gl = document.createElementNS("http://www.w3.org/2000/svg","line");
    gl.setAttribute("x1", pad); gl.setAttribute("x2", w-pad); gl.setAttribute("y1", y); gl.setAttribute("y2", y);
    gl.setAttribute("stroke","#2A2F38"); gl.setAttribute("stroke-dasharray","2 4"); gl.setAttribute("stroke-width","1");
    svg.appendChild(gl);
  }
  if (series.length < 2) {
    const t = document.createElementNS("http://www.w3.org/2000/svg","text");
    t.setAttribute("x", w/2); t.setAttribute("y", h/2); t.setAttribute("text-anchor","middle");
    t.setAttribute("font-family","ui-monospace,monospace"); t.setAttribute("font-size","13"); t.setAttribute("fill","#8B93A1");
    t.textContent = "Kein Intraday-Kurs verfügbar";
    svg.appendChild(t); return;
  }
  const digits = symbolDigits(c.symbol);
  const xs = series.map(p => p[0]), ys = series.map(p => p[1]);
  let yMin = Math.min(...ys), yMax = Math.max(...ys);
  [c.entry, c.stop_loss, c.take_profit].forEach(v => { if (v != null && !isNaN(v)) { yMin = Math.min(yMin, v); yMax = Math.max(yMax, v); } });
  const yPad = (yMax - yMin) * 0.05 || 1;
  yMin -= yPad; yMax += yPad;
  const xMin = xs[0], xMax = xs[xs.length-1];
  const xr = xMax - xMin || 1, yr = yMax - yMin || 1;
  const px = x => pad + (x - xMin) / xr * (w - 2*pad);
  const py = y => h - pad - (y - yMin) / yr * (h - 2*pad);
  const color = c.day_change_pct == null ? "#E8EBF1" : (c.day_change_pct >= 0 ? "#3EC28F" : "#E4573C");
  const fillC = c.day_change_pct == null ? "rgba(232,235,241,0.08)" : (c.day_change_pct >= 0 ? "rgba(62,194,143,0.12)" : "rgba(228,87,60,0.12)");
  const areaPts = series.map(p => `${px(p[0]).toFixed(1)},${py(p[1]).toFixed(1)}`);
  const area = document.createElementNS("http://www.w3.org/2000/svg","path");
  area.setAttribute("d", `M ${px(xMin).toFixed(1)},${(h-pad).toFixed(1)} L ${areaPts.join(" L ")} L ${px(xMax).toFixed(1)},${(h-pad).toFixed(1)} Z`);
  area.setAttribute("fill", fillC); svg.appendChild(area);
  const line = document.createElementNS("http://www.w3.org/2000/svg","polyline");
  line.setAttribute("fill","none"); line.setAttribute("stroke", color); line.setAttribute("stroke-width","1.5");
  line.setAttribute("points", areaPts.join(" ")); svg.appendChild(line);
  function level(v, stroke, label) {
    if (v == null || isNaN(v)) return;
    const y = py(v);
    const ln = document.createElementNS("http://www.w3.org/2000/svg","line");
    ln.setAttribute("x1", pad); ln.setAttribute("x2", w-pad); ln.setAttribute("y1", y); ln.setAttribute("y2", y);
    ln.setAttribute("stroke", stroke); ln.setAttribute("stroke-width","1"); ln.setAttribute("stroke-dasharray","5 4");
    svg.appendChild(ln);
    const tx = document.createElementNS("http://www.w3.org/2000/svg","text");
    tx.setAttribute("x", w-pad-6); tx.setAttribute("y", y-4); tx.setAttribute("text-anchor","end");
    tx.setAttribute("font-family","ui-monospace,monospace"); tx.setAttribute("font-size","10"); tx.setAttribute("fill", stroke);
    tx.textContent = `${label} ${fmt(v, digits)}`; svg.appendChild(tx);
  }
  level(c.entry, "#F0B429", "Entry");
  level(c.stop_loss, "#E4573C", "SL");
  level(c.take_profit, "#3EC28F", "TP");
  for (let i = 0; i <= 4; i++) {
    const yv = yMin + (yMax - yMin) * i / 4, y = py(yv);
    const t = document.createElementNS("http://www.w3.org/2000/svg","text");
    t.setAttribute("x", pad-6); t.setAttribute("y", y+3); t.setAttribute("text-anchor","end");
    t.setAttribute("font-family","ui-monospace,monospace"); t.setAttribute("font-size","10"); t.setAttribute("fill","#5A6272");
    t.textContent = fmt(yv, digits); svg.appendChild(t);
  }
  [0, 0.5, 1].forEach(f => {
    const ts = xMin + xr*f;
    const d = new Date(ts);
    const p = n => String(n).padStart(2,"0");
    const x = px(ts);
    const t = document.createElementNS("http://www.w3.org/2000/svg","text");
    t.setAttribute("x", x); t.setAttribute("y", h-pad+16); t.setAttribute("text-anchor","middle");
    t.setAttribute("font-family","ui-monospace,monospace"); t.setAttribute("font-size","10"); t.setAttribute("fill","#5A6272");
    t.textContent = `${p(d.getUTCHours())}:${p(d.getUTCMinutes())}Z`; svg.appendChild(t);
  });
}

// ── Polling
async function fetchState() {
  try {
    const r = await fetch("/api/state", {cache: "no-store"});
    const s = await r.json();
    LAST_STATE = s;
    // Header
    const modeTag = document.getElementById("mode-tag");
    modeTag.textContent = s.trading_mode + (s.live_execution_confirmed && s.trading_mode === "live" ? " ⚠" : "");
    modeTag.className = "tag " + s.trading_mode;
    document.getElementById("now").textContent = s.now;
    const ss = s.session || {};
    const pill = document.getElementById("session-pill");
    pill.dataset.open = ss.open ? "true" : "false";
    document.getElementById("session-label").textContent = ss.open ? (ss.name || "Open") : "Closed";
    // Data-source pill: live (green) vs. mock (red)
    const ds = s.data_source || {};
    const dpill = document.getElementById("data-pill");
    dpill.dataset.open = ds.live ? "true" : "false";
    const dlab = ds.name === "tradingview_mcp" ? "TV MCP · Live"
               : ds.name === "tradingview_ta"  ? "TradingView · Live"
               : "Mock (keine Live-Daten!)";
    document.getElementById("data-label").textContent = dlab;
    dpill.title = "Datenquelle: " + (ds.name || "unknown") + (ds.last_fetch_ok ? " · Letzter Fetch OK" : " · Kein Live-Fetch");
    // KPIs
    document.getElementById("equity").textContent = fmt(s.equity, 2);
    document.getElementById("equity-sub").textContent = "start 10 000.00";
    const dp = document.getElementById("day-pnl"); dp.textContent = (s.day_pnl >= 0 ? "+" : "") + fmt(s.day_pnl, 2);
    dp.className = "val num " + cls(s.day_pnl);
    document.getElementById("day-pnl-sub").textContent = fmt(s.day_pnl / 10000 * 100, 2) + " %";
    const wp = document.getElementById("week-pnl"); wp.textContent = (s.week_pnl >= 0 ? "+" : "") + fmt(s.week_pnl, 2);
    wp.className = "val num " + cls(s.week_pnl);
    document.getElementById("week-pnl-sub").textContent = fmt(s.week_pnl / 10000 * 100, 2) + " %";
    document.getElementById("positions").textContent = s.open_positions;
    document.getElementById("trades-today").textContent = "trades today " + s.trades_today;
    const k = document.getElementById("kill"); k.textContent = s.kill_switch_engaged ? "ENGAGED" : "OK";
    k.className = "val num " + (s.kill_switch_engaged ? "alert" : "up");
    document.getElementById("kill-reason").textContent = s.kill_switch_engaged ? s.kill_reason : "no trigger";
    const auto = document.getElementById("auto-state"); auto.textContent = s.auto_trading_on ? "ON" : "OFF";
    auto.className = "val num " + (s.auto_trading_on ? "up" : "warn");
    document.getElementById("auto-hint").textContent = (s.trading_mode === "live" && s.live_execution_confirmed && s.auto_trading_on)
      ? "ECHTE Orders werden gesendet" : "signals only";
    document.getElementById("switch-auto").dataset.on = s.auto_trading_on ? "true" : "false";

    renderCapital(s);
    renderHero(s);
    renderSymbols(s);
    renderFeeds(s);
    renderLivebar(s);
    if (OPEN_DETAIL) renderDetail();
  } catch (e) {}
}

function renderLivebar(s) {
  const track = document.getElementById("livebar-track");
  const sigs = (s.signals || []).slice().reverse();
  document.getElementById("lb-count").textContent = sigs.length;
  if (sigs.length === 0) {
    // Statt leer: Live-Reversal-Empfehlungen zeigen, wenn kein Signal aktiv ist.
    const cards = Object.values(s.symbols || {})
      .filter(c => c.suggested_order && c.suggested_order.type && c.suggested_order.type !== "wait")
      .sort((a,b) => (b.reversal_score||0) - (a.reversal_score||0))
      .slice(0, 6);
    if (cards.length === 0) {
      track.innerHTML = `<div class="livebar-empty">Kein aktives Signal — die KI wartet. Sobald ein Setup Grade A/B + ≥ 75 % erreicht oder ein Umkehr-Punkt erkannt wird, erscheint es hier.</div>`;
      return;
    }
    track.innerHTML = cards.map(c => {
      const d = symbolDigits(c.symbol);
      const so = c.suggested_order;
      const dir = (so.type || "").startsWith("buy") ? "long" : "short";
      const oType = (so.type || "").replace("_"," ").toUpperCase();
      return `
        <div class="trade-card ${dir}">
          <div class="head">
            <span class="name">${c.symbol}</span>
            <span class="ot ${so.type}" style="font-family:var(--mono); font-size:11px; padding:2px 7px; border-radius:2px; font-weight:600; letter-spacing:0.06em;">${oType}</span>
          </div>
          <div class="row">
            <span><span class="k">@</span><span class="v">${fmt(so.price, d)}</span></span>
            <span><span class="k">SL</span><span class="v sl">${fmt(so.sl, d)}</span></span>
            <span><span class="k">TP</span><span class="v tp">${fmt(so.tp, d)}</span></span>
            <span><span class="k">R:R</span><span class="v">${fmt(so.rr, 2)}</span></span>
          </div>
          <div class="row"><span class="badge">Umkehr ${Math.round((c.reversal_score||0)*100)}%</span></div>
          <div class="reason">${c.reversal_note || ""}</div>
        </div>`;
    }).join("");
    return;
  }
  track.innerHTML = sigs.slice(0, 8).map(sg => {
    const d = symbolDigits(sg.symbol);
    const dir = (sg.direction || "").toLowerCase();
    const grade = sg.grade ? `<span class="badge">Grade ${sg.grade}</span>` : "";
    const risk = sg.risk_pct ? `<span class="k">RISK</span><span class="v">${Number(sg.risk_pct).toFixed(2)} %</span>` : "";
    const lots = sg.lots ? `<span class="k">LOT</span><span class="v">${Number(sg.lots).toFixed(2)}</span>` : "";
    return `
      <div class="trade-card ${dir}">
        <div class="head">
          <span class="name">${sg.symbol}</span>
          <span class="dir ${dir}">${(sg.direction || "").toUpperCase()}</span>
        </div>
        <div class="row">
          <span><span class="k">ENTRY</span><span class="v">${fmt(sg.entry, d)}</span></span>
          <span><span class="k">SL</span><span class="v sl">${fmt(sg.stop_loss, d)}</span></span>
          <span><span class="k">TP</span><span class="v tp">${fmt(sg.take_profit, d)}</span></span>
          <span><span class="k">R:R</span><span class="v">${fmt(sg.rr, 2)}</span></span>
        </div>
        <div class="row">${risk}${lots}${grade}</div>
        <div class="time">${sg.time || ""}</div>
        <div class="reason">${sg.reason || sg.regime || "signal"}</div>
      </div>`;
  }).join("");
}
function renderFeeds(s) {
  const sf = document.getElementById("signal-feed");
  document.getElementById("signal-count").textContent = s.signals.length;
  if (s.signals.length === 0) {
    sf.innerHTML = `<div class="feed-row" style="color:var(--dim); font-family:var(--sans);">Noch keine Signale.</div>`;
  } else {
    sf.innerHTML = s.signals.slice().reverse().slice(0, 30).map(sg => {
      const d = symbolDigits(sg.symbol);
      const rc = sg.reason ? `<div class="msg" style="color:var(--muted); font-size:11px;">${sg.reason}</div>` : "";
      return `<div class="feed-row ${sg.direction||''}">
        <div class="time">${sg.time}</div>
        <div class="msg"><strong>${sg.symbol}</strong> ${(sg.direction||'').toUpperCase()} @ ${fmt(sg.entry, d)} · SL ${fmt(sg.stop_loss, d)} · TP ${fmt(sg.take_profit, d)} · rr ${fmt(sg.rr,2)}</div>
        ${rc}
      </div>`;
    }).join("");
  }
  const ef = document.getElementById("event-feed");
  if (s.events.length === 0) {
    ef.innerHTML = `<div class="feed-row" style="color:var(--dim); font-family:var(--sans);">Keine Events.</div>`;
  } else {
    ef.innerHTML = s.events.slice().reverse().slice(0, 60).map(ev => {
      let c = "";
      if (ev.kind === "guard" || ev.kind === "warn") c = "warn";
      if (ev.kind === "error" || ev.kind === "kill" || ev.kind === "alert") c = "alert";
      return `<div class="feed-row ${c}"><div class="time">${ev.time} · ${ev.kind}</div><div class="msg">${ev.message}</div></div>`;
    }).join("");
  }
}

// ── Controls
document.getElementById("switch-auto").addEventListener("click", async () => {
  const on = document.getElementById("switch-auto").dataset.on !== "true";
  await fetch("/api/auto-trading", {method:"POST", body: JSON.stringify({on})});
  fetchState();
});
document.getElementById("btn-kill-release").addEventListener("click", async () => { await fetch("/api/kill/release", {method:"POST"}); fetchState(); });
document.getElementById("btn-emergency").addEventListener("click", async () => { await fetch("/api/emergency-stop", {method:"POST"}); fetchState(); });
document.getElementById("btn-test-push").addEventListener("click", async () => { await fetch("/api/notify/test", {method:"POST"}); setTimeout(fetchState, 400); });
document.getElementById("btn-mt5-ping").addEventListener("click", async () => { await fetch("/api/mt5/ping", {method:"POST"}); setTimeout(fetchState, 400); });

// Kapital-Eingabe
document.getElementById("cap-save").addEventListener("click", async () => {
  const amount = parseFloat(document.getElementById("cap-amount").value || "0");
  const risk = parseFloat(document.getElementById("cap-risk").value || "1");
  if (!amount || amount < 100) { alert("Bitte gib ein Kapital ≥ 100 USD ein."); return; }
  await fetch("/api/capital", {method:"POST", body: JSON.stringify({capital: amount, risk_pct: risk})});
  setTimeout(fetchState, 400);
});

function renderCapital(s) {
  const cap = s.user_capital;
  const risk = s.max_risk_pct || 1.0;
  const amtInput = document.getElementById("cap-amount");
  const riskSel = document.getElementById("cap-risk");
  if (cap && !amtInput.value) amtInput.value = cap;
  if (risk && riskSel.value != String(risk)) riskSel.value = String(risk);
  const basis = cap ? cap : s.equity;
  const maxLoss = basis * risk / 100.0;
  document.getElementById("cap-max-loss").textContent = fmt(maxLoss, 2) + " USD";
  document.getElementById("cap-basis").textContent = cap
    ? `Dein Kapital ${fmt(cap, 0)} USD`
    : `Broker-Equity ${fmt(s.equity, 2)} USD`;
  document.getElementById("cap-hint").textContent = cap
    ? `Position-Sizer nutzt ${fmt(cap, 0)} USD als Basis (${risk} % pro Trade)`
    : `Ohne Eingabe wird das Broker-Equity verwendet (aktuell ${fmt(s.equity, 2)} USD).`;
}

fetchState();
setInterval(fetchState, REFRESH_SEC * 1000);
</script>
</body>
</html>
"""


class _Handler(BaseHTTPRequestHandler):
    state: DashboardState = None  # type: ignore
    refresh_seconds: int = 5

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
            self._respond(200, b"{}", "application/json"); return
        if self.path == "/api/emergency-stop":
            self.state.emergency_stop()
            self.state.log_event("dashboard", "EMERGENCY STOP triggered")
            self._respond(200, b"{}", "application/json"); return
        if self.path == "/api/notify/test":
            self.state.request_test_push()
            self.state.log_event("dashboard", "test push requested")
            self._respond(200, b"{}", "application/json"); return
        if self.path == "/api/mt5/ping":
            self.state.request_mt5_ping()
            self._respond(200, b"{}", "application/json"); return
        if self.path == "/api/capital":
            cap = payload.get("capital")
            risk = payload.get("risk_pct")
            self.state.set_user_capital(
                float(cap) if cap is not None else None,
                float(risk) if risk is not None else None,
            )
            self.state.log_event("dashboard",
                f"Kapital {cap} USD @ Risiko {risk}% gesetzt")
            self._respond(200, json.dumps({
                "capital": self.state.user_capital,
                "risk_pct": self.state.user_risk_pct,
            }).encode(), "application/json")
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
