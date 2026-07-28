# Trading-KI

Ein modularer Signal- und Trading-Bot für **24/7-Märkte** — Crypto-Majors,
Gold/Silber und FX. Läuft dauerhaft, holt Marktdaten via
[TradingView MCP](https://github.com/atilaahmettaner/tradingview-mcp),
erkennt die Regime aus dem Chart (Range / Trend / Against-the-Grain),
prüft Confluence mit TradingView-Indikatoren und Deinen eigenen JSON-
Mustern, respektiert harte Risk-Guards und schickt Push-Nachrichten via
Pushover. Optional: Auto-Trading via MetaTrader 5 (FX/Metalle) — die
Live-Türen liegen im Browser-Dashboard.

> **Wichtig, bevor Du weiterliest:** Es gibt kein Trading-System, das
> „immer gewinnt". Dieses Repo ist ein solides Grundgerüst mit klarer
> Risikoführung — es macht Trading *disziplinierter*, nicht *risikofrei*.
> Starte mit Papertrading. Erst dann Demo. Und danach **nur mit Geld,
> dessen Verlust Du emotional wie finanziell tragen kannst.**

---

## Highlights

- **Chart-Analyzer für Gold + Major FX** — Fokus auf XAUUSD, EURUSD, GBPUSD,
  USDJPY, AUDUSD, USDCAD im 1-Stunden-Chart.
- **Wende-Radar** — dedizierter Reversal-Detektor mit 9 gewichteten Mustern:
  klassisch (Engulfing, Pin Bar, RSI/MACD/BB-Extreme), Price Action (Doji
  am S/R) und Smart-Money-Concepts (Liquidity Sweep, CHoCH, MTF-Konflikt).
  Ausgabe ist immer Richtung + 0..1-Vertrauen + konkrete Muster-Liste.
- **E-Mail-Push bei Wenden** — sobald ein Reversal die Konfidenz-Schwelle
  reißt, geht sofort eine SMTP-Mail raus (dedup per Symbol+Muster, um
  Inbox-Flooding zu vermeiden).
- **Weiß-Schwarz-Dashboard** auf http://127.0.0.1:8080/ — strikte
  Zweifarb-Palette, oben ein Wende-Radar-Panel, unten die vollständige
  Chart-Read-Tabelle.
- **Chart-Regime-Erkennung** — Range / Trend / Against-the-Grain, jedes
  Regime bringt sein eigenes Entry-, SL- und TP-Rezept.
- **Multi-Timeframe-Alignment** — Weekly → Daily → 4H → 1H,
  Signal feuert nur, wenn die höheren Timeframes zustimmen.
- **Confluence-Detektoren** — Marktstruktur, RSI+MACD, TV-Recommendation,
  MTF-Alignment, Chart-Regime, Reversal, plus deine `patterns/*.json`.
- **Harte Risk-Guards** — Tages-/Wochen-Loss-Limit, Max-Positionen,
  Spread-Cap (in Pips und %), News-Blackout. Auslösen → Kill-Switch.
- **Chat-Log in Git** — jede Design-Session als Markdown unter
  `chat_log/`; `src/chat_context.py` lädt sie beim Start, damit neue
  Claude-Sessions den Kontext übernehmen.
- **Vier-Türen-Prinzip für Live** — nichts wird real ausgeführt,
  bis alle vier Türen bewusst offen sind.

## Was das System *nicht* kann

- Keine „garantierten" Trades. Realistisch: 55–65 % Win-Rate bei sauberer
  R:R-Struktur.
- Kein Machine Learning aus 5 Chart-Bildern. Was funktioniert: Deine
  Bilder werden zu Regeln in `patterns/*.json` — die Engine matcht sie.
- Historische Backtests laufen nicht in dieser Loop; dafür ist die MCP
  mit `backtest_strategy` / `walk_forward_backtest_strategy` da.

---

## Setup

### 1. Python-Umgebung

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Der TradingView-MCP-Client (`tradingview-mcp-server`) ist die Default-
Datenquelle und funktioniert auf **allen OS ohne Broker-Konto**.
`MetaTrader5` wird nur auf Windows installiert — dort brauchst Du das
MT5-Terminal für echtes Auto-Trading.

### 2. Secrets

```bash
cp .env.example .env
# .env öffnen und ausfüllen
```

Benötigt:

- **E-Mail (SMTP)**: für Gmail App-Passwort anlegen
  (https://myaccount.google.com/apppasswords) → `EMAIL_SMTP_HOST`,
  `EMAIL_SMTP_PORT`, `EMAIL_SMTP_USER`, `EMAIL_SMTP_PASSWORD`, `EMAIL_TO`.
  Port 465 = SSL (empfohlen), 587 = STARTTLS.
- **Pushover** (optional, alternativer Kanal): Account auf
  https://pushover.net, `PUSHOVER_TOKEN` + `PUSHOVER_USER`. Aktivieren
  mit `notifications.channel: pushover` in `config.yaml`.
- **MT5** (nur für echtes Auto-Trading FX/Metalle): Login, Passwort,
  Server-Name vom Broker. Fang mit einem **Demo-Konto** an.
- Optional: `NEWSAPI_KEY` (kostenlos auf newsapi.org),
  `MARKETAUX_API_TOKEN` (für Krypto-News via TV-MCP).

### 3. Konfiguration prüfen

`config.yaml` durchgehen. Defaults sind konservativ:

- `data.source: tradingview_mcp`
- `mode.trading_mode: paper`
- `mode.live_execution_confirmed: false`
- `risk.risk_per_trade_pct: 0.5`
- `risk.max_daily_loss_pct: 2.0`
- Symbols: `BTCUSDT, ETHUSDT, SOLUSDT, BNBUSDT, XRPUSDT, XAUUSD, EURUSD`

Nichts davon anheben, bis Du Wochen Paper-Trading gesehen hast.

### 4. Start

```bash
python -m src.main
```

Prozess läuft dauerhaft. Log unter `logs/trading_ki.log`, Trade-Journal
`logs/trades.jsonl`. Browser: **http://127.0.0.1:8080/**.

---

## Vier-Türen-Prinzip für Live-Trading

**Alle vier Türen müssen bewusst geöffnet werden — jede eine bewusste Tat:**

1. `config.yaml` → `mode.trading_mode: live`
2. `config.yaml` → `mode.live_execution_confirmed: true`
3. `.env` → echte MT5-Zugangsdaten (nicht die Demo)
4. Browser-Dashboard → Klick auf **Auto-Trading AN**

Fehlt eine Tür, produziert das System nur Signale und Paper-Fills.
Das ist Absicht.

---

## Chart-Regime — was passiert wann

Aus dem Referenz-Schema stammen die drei Regime:

| Regime            | Entry-Idee                              | SL                     | TP                     |
|-------------------|-----------------------------------------|------------------------|------------------------|
| **Range**         | Long an Support, Short an Resistance    | 0.5·ATR hinter S/R     | Gegenüberliegendes S/R |
| **Trend**         | Pullback in die 50-EMA, Richtung H4/D   | 1.5·ATR hinter Entry   | 3.0·ATR vor Entry      |
| **Against-Grain** | Fade RSI-Extremwert (nur wenn erlaubt)  | 1.5·ATR                | 3.0·ATR (kleine Größe) |

`config.yaml → strategy.regime.against_grain_ok: false` schließt
Counter-Trend-Trades komplett aus (Default).

---

## Deine Chart-Muster hinzufügen

1. Schick mir ein Bild mit dem Setup.
2. Ich schreibe daraus eine Regel-Datei nach `patterns/<name>.json`
   (Format siehe `patterns/README.md`).
3. Beim nächsten Poll ist die Regel aktiv. Wenn sie zum Regime passt,
   erhöht sie die Confluence — bei ausreichend Konfluenz kommt sofort
   eine Pushover-Nachricht.

Beispiel `patterns/example_gold_break_asia_high.json` liegt bei.

---

## Tests

```bash
python -m pytest -q
```

Es gibt Tests für Indikatoren, User-Pattern-DSL, Risk-Guards, den
TradingView-Feed-Adapter, den Chart-Analyzer und den Dashboard-State.
Neue Detektoren oder Muster → neuer Test.

---

## Projektstruktur

```
Trading-KI/
├── config.yaml                     Tunables
├── .env.example                    Secrets-Vorlage
├── requirements.txt
├── src/
│   ├── main.py                     Scheduler + Orchestrierung
│   ├── config.py                   YAML + .env laden
│   ├── data/
│   │   ├── tradingview_feed.py     TV-MCP-Client (Default, 24/7)
│   │   ├── mt5_feed.py             MT5-Live-Feed + MockFeed
│   │   └── news_feed.py            ForexFactory + NewsAPI
│   ├── analysis/
│   │   ├── indicators.py           EMA / RSI / ATR / MACD (Legacy)
│   │   ├── patterns.py             trend_ema / rsi_reversal / break-and-retest
│   │   ├── signal.py               Legacy-Signalbau (MT5-Pfad)
│   │   ├── chart_analyzer.py       Regime-Erkennung + Chart-Read
│   │   └── tv_signal.py            TV-Signalbau (Default)
│   ├── patterns_engine/
│   │   └── user_patterns.py        JSON-Regel-DSL
│   ├── risk/
│   │   ├── guards.py               Kill-Switch, Blackouts, Caps
│   │   └── position_sizer.py       Lot-Sizing nach %-Risiko
│   ├── execution/
│   │   ├── paper.py                Simulator
│   │   └── mt5_broker.py           Echte Orders
│   ├── notify/
│   │   └── pushover.py             Push-Nachrichten
│   └── dashboard/
│       ├── state.py                Threadsicherer In-Memory-State
│       └── server.py               HTTP-Server (stdlib) + HTML/JS
├── patterns/                       Deine Muster (JSON)
├── logs/
└── tests/
```

---

## Roadmap

- [ ] Backtester (bekommt historische Bars via MCP-Backtest-Tool)
- [ ] Trailing-Stop-Logik
- [ ] Session-Filter (nur London-/NY-Overlap für FX; Crypto immer)
- [ ] Telegram als zusätzlicher Notification-Kanal
- [ ] Optional: LLM-Chart-Analyse als eigenständige "Scout"-Loop

---

## Haftungsausschluss

Software wird „wie besehen" bereitgestellt. Trading mit Hebel kann zum
Totalverlust führen. Die Autoren dieses Codes übernehmen keinerlei
Haftung für Handelsverluste. Verwende das System zuerst auf einem
Demo-Konto, verstehe den Code, und schalte Live-Trading erst frei, wenn
Du die Strategie über einen aussagekräftigen Zeitraum profitabel geführt
hast.
