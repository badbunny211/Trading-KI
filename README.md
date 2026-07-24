# Trading-KI

Signal- und Trading-Bot mit engem Fokus: **Forex-Majors + Gold auf M15**,
mit 4H-Trendfilter. Datenquelle ist die
[TradingView MCP](https://github.com/atilaahmettaner/tradingview-mcp);
Live-Ausführung geht wahlweise über MetaTrader 5 (Windows). Regime-
Erkennung nach dem Schema Range / Trend / Against-the-Grain, Konfluenz aus
mehreren TV-Detektoren plus Deinen eigenen JSON-Mustern, harte Risk-Guards
inklusive Session-Filter, und ein Browser-Dashboard mit tagesaktuellem
Intraday-Chart pro Symbol.

> **Wichtig, bevor Du weiterliest:** Es gibt kein Trading-System, das
> „immer gewinnt". Dieses Repo ist ein solides Grundgerüst mit klarer
> Risikoführung — es macht Trading *disziplinierter*, nicht *risikofrei*.
> Starte mit Papertrading. Erst dann Demo. Und danach **nur mit Geld,
> dessen Verlust Du emotional wie finanziell tragen kannst.**

---

## Highlights

- **Nur FX-Majors + Gold** — EUR/GBP/USD/JPY/AUD/CAD/CHF + XAUUSD.
  Bewusst kein Crypto, kein Silber, keine Exoten — enger Fokus, klarer Edge.
- **Analyse-Timeframe M15** mit 4H-Trendfilter und Multi-TF-Alignment
  (Weekly → Daily → 4H → 1H → 15m).
- **Session-Filter** — neue Trades nur in London- oder NY-Session,
  Wochenend-Blackout automatisch.
- **Chart-Regime-Erkennung** aus dem Referenz-Schema (Range / Trend /
  Against-the-Grain), jedes Regime bringt sein eigenes Entry-, SL- und
  TP-Rezept.
- **Konfluenz-Detektoren** — TV-Marktstruktur, RSI+MACD, TV-Recommendation,
  MTF-Alignment, Chart-Regime, und Deine `patterns/*.json`.
- **Harte Risk-Guards** — Tages-/Wochen-Loss-Limit, Max-Positionen,
  Session-Fenster, Spread-Cap, News-Blackout. Auslösen → Kill-Switch.
- **Browser-Dashboard** auf http://127.0.0.1:8080/ — Live-Equity,
  Positionen, Signal-Feed, **Sparkline des heutigen Kursverlaufs
  in jeder Symbol-Karte** und **ausklappbarer Detail-Chart mit
  Entry/SL/TP-Overlay bei Klick**.
- **Autonomes MT5-Auto-Trading** — der Broker öffnet die Verbindung
  selbst, wählt den passenden Filling-Modus (IOC/FOK/RETURN) je nach
  Broker, rundet SL/TP korrekt und schreibt ein Trade-Journal.
- **Vier-Türen-Prinzip für Live** — nichts wird real ausgeführt,
  bis alle vier Türen bewusst offen sind.

## Was das System *nicht* kann

- Keine „garantierten" Trades. Realistisch: 55–65 % Win-Rate bei sauberer
  R:R-Struktur.
- Kein Machine Learning aus 5 Chart-Bildern. Was funktioniert: Deine
  Bilder werden zu Regeln in `patterns/*.json` — die Engine matcht sie.
- Kein Backtester in dieser Loop; die TradingView MCP kann das per
  `backtest_strategy` / `walk_forward_backtest_strategy` separat.

---

## Setup

### 1. Python-Umgebung

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Datenquellen-Reihenfolge (automatisch):

1. **`tradingview-mcp-server`** — voll-featured, wenn installiert
2. **`tradingview-ta`** — direkter Live-Zugriff auf TradingView-Indikatoren
   (kein API-Key nötig, immer verfügbar)
3. **Mock** — deterministische Fake-Daten, nur wenn beide Live-Quellen
   fehlen

Der aktuell aktive Modus steht **oben rechts im Dashboard**:
`TradingView · Live` (grün), `TV MCP · Live` (grün) oder
`Mock (keine Live-Daten!)` (rot). Wenn du Rot siehst, laufen keine echten
Marktdaten und die App macht nur Simulation.

`MetaTrader5` wird nur auf Windows installiert (Auto-Trading).

### 2. Secrets

```bash
cp .env.example .env
```

- **Pushover** — Account auf https://pushover.net, App laden, neue
  *Application* erstellen → `PUSHOVER_TOKEN` + `PUSHOVER_USER`.
- **MT5** (nur für echtes Auto-Trading): Login, Passwort, Server vom
  Broker. Fang mit Demo-Konto an. Siehe MT5-Setup unten.
- Optional: `NEWSAPI_KEY`, `MARKETAUX_API_TOKEN`.

### 3. Start

```bash
python -m src.main
```

Prozess läuft dauerhaft. Log unter `logs/trading_ki.log`, Trade-Journal
`logs/trades.jsonl`. Browser: **http://127.0.0.1:8080/**.

Auf der Symbol-Karte siehst Du oben rechts die Tagesveränderung in Prozent
und darunter eine 1-Minuten-Sparkline. **Klick auf die Karte** öffnet einen
größeren Chart des heutigen Tages mit eingezeichneten Entry/SL/TP-Linien,
wenn ein Setup aktiv ist. Die Daten kommen kostenlos von Yahoo Finance
und werden 60 s im Prozess gecacht (in `config.yaml` unter
`dashboard.intraday_cache_seconds` änderbar).

---

## MT5-Setup (für echtes Auto-Trading)

Diese Schritte sind einmalig, danach schaltest Du nur noch die vier
Türen um.

1. **Windows-Umgebung**. MetaTrader 5 hat kein macOS-/Linux-Binary mit
   Python-API. Optionen:
   - eigener Windows-PC
   - Parallels/VMware auf dem Mac
   - Windows-VM auf einem Cloud-Host (z.B. Contabo, Vultr, Hetzner)
     für 24/5-Betrieb.
2. **Broker** wählen (kostenlose Demo-Konten, kein Einzahlungszwang):
   - **IC Markets** (`ICMarkets-Demo…`)
   - **Pepperstone** (`Pepperstone-Demo`)
   - **RoboForex** (`RoboForex-ECN`)
   - **Tickmill** (`Tickmill-Demo`)
3. Demo-Konto beim Broker eröffnen. Du bekommst per E-Mail:
   - `Login` (Nummer)
   - `Password`
   - `Server` (z.B. `ICMarkets-Demo02`)
4. **MT5-Terminal** vom Broker herunterladen und installieren. Einmal
   starten, mit den Demo-Credentials einloggen und in der Werkzeugleiste
   **"Algo Trading" aktivieren** (grüner Knopf oben).
5. In "Marktübersicht" per Rechtsklick → "Alle anzeigen" prüfen, dass
   `EURUSD`, `GBPUSD`, `USDJPY`, `AUDUSD`, `USDCAD`, `USDCHF`, `XAUUSD`
   sichtbar sind. Der Broker muss ggf. XAUUSD anders benennen (z.B.
   `GOLD`) — dann Symbol in `config.yaml` entsprechend anpassen.
6. Python 3.10+ und dieses Repo auf dieselbe Windows-Maschine.
   `pip install -r requirements.txt` — `MetaTrader5` wird durch den
   `sys_platform == "win32"`-Marker automatisch mitinstalliert.
7. `.env` befüllen:
   ```
   MT5_LOGIN=1234567
   MT5_PASSWORD=dein_demo_passwort
   MT5_SERVER=ICMarkets-Demo02
   MT5_PATH=            # leer lassen für Auto-Detect
   ```

Erster Test: `python -m src.main` starten. Im Log muss stehen:
`MT5 connected. broker=<Name> server=<Server> …`. Fehlt das oder gibt es
`initialize failed`, prüfe: Terminal läuft, "Algo Trading" ist an,
Credentials sind für **dieses** Server-Profil ausgestellt.

### Deine Credentials sicher einrichten

`Login`, `Passwort` und `Server`-Name sind sensibel — mit allen drei
kann jemand auf deinem Konto handeln. Regeln:

1. **Nur in `.env`** — die Datei ist per `.gitignore` ausgeschlossen und
   verlässt nie den Rechner.
2. **Nicht in Chat / GitHub / Screenshots posten.** Auch Demo-Konten
   nicht — jemand kann darüber deinen Broker-Namen und dein Verhalten
   analysieren.
3. **Nicht in `config.yaml`.** Diese Datei wird committet.
4. Wenn du versehentlich etwas geleakt hast: Broker anrufen und
   Passwort zurücksetzen. Bei MT5 geht das direkt im Terminal
   (Rechtsklick auf Konto → „Passwort ändern").
5. **Für Live-Konten**: separate Passwort-Manager (Bitwarden/1Password),
   und behalte `trading_mode: paper` in der Config bis du wirklich
   sicher bist.

---

## Vier-Türen-Prinzip für Live-Trading

**Alle vier Türen müssen bewusst geöffnet werden — jede eine bewusste Tat:**

1. `config.yaml` → `mode.trading_mode: live`
2. `config.yaml` → `mode.live_execution_confirmed: true`
3. `.env` → echte MT5-Zugangsdaten (nicht die Demo, sobald Du live gehst)
4. Browser-Dashboard → Klick auf **Auto-Trading AN**

Fehlt eine Tür, produziert das System nur Signale und Paper-Fills.
Der Config-Validator wirft schon beim Start einen Fehler, wenn Du
`live` + `confirmed=true` ohne Credentials in `.env` startest.

---

## Risk-Shape · SL / TP

Zwei harte Regeln formen jeden Trade:

- **SL maximal 30 Pips** vom Entry. Der ATR-basierte SL wird
  automatisch gecappt (`config.yaml → risk.max_sl_pips`, pro Symbol).
  Ein zusätzlicher Guard blockt jede Order, die diese Grenze reißt.
- **R:R exakt 4:1** — der Chart-Analyzer setzt TP als `4 × SL-Distanz`
  in Trend- und Against-Grain-Setups. Im Range-Regime nutzt er die
  gegenüberliegende S/R-Kante, sofern das ≥ 4:1 ist; sonst wird das
  Signal verworfen.

Das entspricht der 80/20-Idee: pro Trade riskierst du 1 Einheit
Verlust für 4 Einheiten Gewinn. Bei 55 % Trefferquote ist das schon
statistisch profitabel.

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

## Session-Filter

FX + Gold laufen zwar Sonntag 22 UTC bis Freitag 22 UTC nahezu
durchgehend, aber Setups außerhalb der London-/NY-Overlaps verlieren
statistisch. Standard:

```yaml
sessions:
  enabled: true
  windows:
    - { name: london,     start: "07:00", end: "16:00" }
    - { name: ny_overlap, start: "12:00", end: "21:00" }
  weekend_blackout: true
```

---

## Deine Chart-Muster hinzufügen

1. Schick mir ein Bild mit dem Setup.
2. Ich schreibe daraus eine Regel-Datei nach `patterns/<name>.json`
   (Format siehe `patterns/README.md`).
3. Beim nächsten Poll ist die Regel aktiv. Wenn sie zum Regime passt,
   erhöht sie die Konfluenz — bei ausreichend Konfluenz kommt sofort
   eine Pushover-Nachricht.

---

## Tests

```bash
python -m pytest -q
```

Aktuell 56 Tests grün — Indikatoren, User-Pattern-DSL, Risk-Guards
(inkl. Session), TradingView-Feed (Adapter + Yahoo-Parser + Cache),
Chart-Analyzer, Signal-Bau, Dashboard-State, MT5-Broker-Helper,
Config-Validator.

---

## Projektstruktur

```
Trading-KI/
├── config.yaml                     Tunables (FX + Gold, M15)
├── .env.example                    Secrets-Vorlage
├── requirements.txt
├── src/
│   ├── main.py                     Scheduler + Orchestrierung
│   ├── config.py                   YAML + .env laden + Validierung
│   ├── data/
│   │   ├── tradingview_feed.py     TV-MCP-Client + Yahoo Intraday
│   │   ├── mt5_feed.py             MT5-Live-Feed + MockFeed
│   │   └── news_feed.py            ForexFactory + NewsAPI
│   ├── analysis/
│   │   ├── indicators.py           EMA / RSI / ATR / MACD (Legacy)
│   │   ├── patterns.py             Legacy-Detektoren
│   │   ├── signal.py               Legacy-Signalbau (MT5-Pfad)
│   │   ├── chart_analyzer.py       Regime-Erkennung + Chart-Read
│   │   └── tv_signal.py            TV-Signalbau (Default)
│   ├── patterns_engine/
│   │   └── user_patterns.py        JSON-Regel-DSL
│   ├── risk/
│   │   ├── guards.py               Kill-Switch, Session, Spread, News
│   │   └── position_sizer.py       Lot-Sizing nach %-Risiko
│   ├── execution/
│   │   ├── paper.py                Paper-Broker + Journal
│   │   └── mt5_broker.py           Live-Broker (Windows) + Journal
│   ├── notify/
│   │   └── pushover.py             Push-Nachrichten
│   └── dashboard/
│       ├── state.py                Threadsicherer In-Memory-State
│       └── server.py               HTTP + HTML + Sparkline + Overlay
├── patterns/                       Deine Muster (JSON)
├── logs/
└── tests/
```

---

## Roadmap

- [ ] Backtester (bekommt historische Bars via MCP-Backtest-Tool)
- [ ] Trailing-Stop-Logik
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
