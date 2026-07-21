# Trading-KI

Ein modularer Signal- und Trading-Bot für Major-FX + Gold/Silber. Läuft
dauerhaft, prüft alle 5 Minuten neue Kurse, berücksichtigt aktuelle News,
erkennt technische Muster (inklusive Deiner eigenen aus Chart-Bildern) und
schickt Push-Benachrichtigungen via Pushover. Optional: Auto-Trading via
MetaTrader 5.

> **Wichtig, bevor Du weiterliest:** Es gibt kein Trading-System, das
> „immer gewinnt". Dieses Repo ist ein solides Grundgerüst mit klarer
> Risikoführung — es macht Trading *disziplinierter*, nicht *risikofrei*.
> Starte mit Papertrading. Wechsle erst auf ein Demo-Konto. Und danach
> **nur mit Geld, dessen Verlust Du emotional wie finanziell tragen kannst.**

---

## Was das System kann

- **Multi-Timeframe-Analyse**: Trend auf H4, Einstieg auf M15.
- **Konfluenz-Signale** aus mehreren Detektoren (EMA-Stack, RSI-Reversal,
  Break-and-Retest) plus Deiner eigenen Muster.
- **Nachrichten-Integration**: ForexFactory-Wirtschaftskalender (kein
  API-Key) für die News-Blackout-Zone, optional NewsAPI für
  Sentiment-Scoring.
- **Harte Risk-Guards**: Tages-Loss-Limit, Wochen-Loss-Limit,
  Max-Positionen, Spread-Cap, News-Blackout. Bei Auslösung → Kill-Switch
  für den Rest des Tages.
- **ATR-basierte SL/TP** mit Mindest-R:R.
- **Pushover-Benachrichtigungen** für Signale, Trades, Fehler, Kill-Switch,
  Tageszusammenfassung.
- **Zwei Ausführungsmodi**: Paper (simuliert) und MT5 (real). Live-Trading
  hat einen zusätzlichen manuellen Bestätigungsschalter (Zwei-Schlüssel-Prinzip).

## Was das System *nicht* kann

- Keine „garantierten" Trades. Realistisch: 55–65 % Win-Rate bei sauberer
  R:R-Struktur wäre schon ein sehr gutes Ergebnis.
- Kein Machine Learning aus 5 Chart-Bildern. Was funktioniert: Ich lese
  Deine Bilder und schreibe die Muster als Regeln in
  `patterns/*.json` — die Engine matcht sie dann live.
- Keine automatische Marktanalyse per LLM zur Laufzeit. Der News-Anteil
  ist Kalender + Header-Sentiment. Wenn Du LLM-Analysen willst, ist das
  ein späterer Ausbau.

---

## Setup

### 1. Python-Umgebung

```bash
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Auf **macOS/Linux** wird das Paket `MetaTrader5` nicht installiert —
das ist ok, das Signal-System läuft mit einem `MockFeed`. Für echtes
MT5 brauchst Du eine **Windows-Maschine mit installiertem MT5-Terminal**.

### 2. Secrets

```bash
cp .env.example .env
# .env öffnen und ausfüllen
```

Benötigt:

- **Pushover**: Account anlegen auf https://pushover.net, Handy-App laden,
  eine neue *Application* erstellen. Du bekommst einen `API Token` (=`PUSHOVER_TOKEN`)
  und Deinen `User Key` (=`PUSHOVER_USER`).
- **MT5** (nur wenn Du echtes Trading willst): Login, Passwort, Server-Name
  vom Broker. Fang mit einem **Demo-Konto** an.
- Optional: `NEWSAPI_KEY` (kostenlos auf newsapi.org).

### 3. Konfiguration prüfen

`config.yaml` durchgehen. Die Defaults sind konservativ:

- `trading_mode: paper`
- `live_execution_confirmed: false`
- `risk_per_trade_pct: 0.5`
- `max_daily_loss_pct: 2.0`

Nichts davon ändern, bis Du Wochen Paper-Trading gesehen hast.

### 4. Start

```bash
python -m src.main
```

Der Prozess läuft dauerhaft. Log unter `logs/trading_ki.log`, Trade-Journal
unter `logs/trades.jsonl`.

### 5. Browser-Dashboard

Nach dem Start öffnest Du im Browser:

```
http://127.0.0.1:8080/
```

Was Du dort siehst und tun kannst:

- **Equity, Tages-/Wochen-PnL, Trades heute**
- **Offene Positionen** (paper oder MT5) mit SL/TP
- **Letzte Signale** (M15-Chart) mit Entry, SL, TP, R:R, Konfidenz
- **User-Patterns**, die aktuell geladen sind
- **Event-Log** (Signale, Blocks, Kills, Öffnungen, Fehler)
- **Steuerung**:
  - `Auto-Trading AN` — schaltet die MT5-Auto-Ausführung ein (nur wenn
    beide YAML-Schlüssel gesetzt sind, sonst Fehler)
  - `Auto-Trading AUS` — Signale werden weiter erzeugt, aber ohne Order
  - `NOT-STOPP` — Kill-Switch sofort scharf, keine neuen Trades
  - `Kill-Switch aufheben` — Kill-Switch zurücksetzen

Wenn Du den Rechner mit anderen teilst oder das Dashboard über das lokale
Netzwerk erreichen willst, setz `web.host: 0.0.0.0` in `config.yaml` und
pack einen Reverse-Proxy mit Login davor. Das Dashboard hat absichtlich
keine eigene Authentifizierung — sichere Dich auf Netzwerkebene.

---

## Vom Paper-Trading zum Live-Trading (MT5-Auto-Ausführung)

**Vier Türen zum Live-Konto** — alle vier müssen bewusst geöffnet werden:

1. `config.yaml` → `mode.trading_mode: live`
2. `config.yaml` → `mode.live_execution_confirmed: true`  ← der „scharfe" Schalter
3. `.env` → echte MT5-Zugangsdaten (nicht die Demo).
4. Im Browser-Dashboard auf **„Auto-Trading AN"** klicken.

Damit trennt sich die Verantwortung: die YAML-Schlüssel sind eine
statische Freigabe (`ist Auto-Trading überhaupt zulässig?`), der
Dashboard-Toggle ist der laufende Steuerknopf (`schicke ich gerade Orders raus?`).
So kannst Du im Alltag pausieren, ohne Config zu editieren.

Fehlt einer der vier Schritte, bleibt das System bei Signalen — Push per
Pushover, keine Order.

---

## Deine Chart-Muster hinzufügen

1. Schick mir ein Bild mit dem Setup.
2. Ich schreibe daraus eine Regel-Datei nach `patterns/<name>.json`
   (Format siehe `patterns/README.md`).
3. Beim nächsten Poll ist die Regel aktiv. Wenn sie matcht,
   kommt sofort eine Pushover-Nachricht.

Beispiel `patterns/example_gold_break_asia_high.json` liegt bei.

---

## Tests

```bash
python -m pytest -q
```

Es gibt Tests für die Indikatoren, den Pattern-DSL und die Risk-Guards.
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
│   │   ├── mt5_feed.py             MT5-Live-Feed + MockFeed
│   │   └── news_feed.py            ForexFactory + NewsAPI
│   ├── analysis/
│   │   ├── indicators.py           EMA / RSI / ATR / MACD
│   │   ├── patterns.py             trend_ema / rsi_reversal / break-and-retest
│   │   └── signal.py               Konfluenz + Signalbau
│   ├── patterns_engine/
│   │   └── user_patterns.py        JSON-Regel-DSL
│   ├── risk/
│   │   ├── guards.py               Kill-Switch, Blackouts, Caps
│   │   └── position_sizer.py       Lot-Sizing nach %-Risiko
│   ├── execution/
│   │   ├── paper.py                Simulator
│   │   └── mt5_broker.py           Echte Orders
│   └── notify/
│       └── pushover.py             Push-Nachrichten
├── patterns/                       Deine Muster (JSON)
├── logs/
└── tests/
```

---

## Roadmap

- [ ] Backtester (bekommt historische Bars, spielt die Strategie durch)
- [ ] Trailing-Stop-Logik
- [ ] Session-Filter (nur London-/NY-Overlap traden)
- [ ] Dashboard (equity-curve, current trades, kill-switch state)
- [ ] Telegram als zusätzlicher Notification-Kanal
- [ ] Optional: LLM-Chart-Analyse in einer separaten „scout"-Loop

---

## Haftungsausschluss

Software wird „wie besehen" bereitgestellt. Trading mit Hebel kann zum
Totalverlust führen. Die Autoren dieses Codes übernehmen keinerlei Haftung
für Handelsverluste. Verwende das System zuerst auf einem Demo-Konto,
verstehe den Code, und schalte Live-Trading erst frei, wenn Du die
Strategie über einen aussagekräftigen Zeitraum profitabel geführt hast.
