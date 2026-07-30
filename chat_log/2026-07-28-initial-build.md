# 2026-07-28 · Initial Build

Erste Session, in der die App auf Gold + Major FX mit 1H-Analyse,
Reversal-Detektoren und E-Mail-Push umgebaut wurde.

## User-Anforderungen

**User:** „Ich möchte dass du eine KI App baust die mir hilft Charts,
wie Gold und Forex besser zu analysieren als mein Co-Assistenten. Du
sollst im Tradingview die Charts analysieren im 1 Stunden Frame und die
App soll weis schwarz aufgebaut sein, man soll mögliche Wendungen
gesehen bekommen und eine Push Benachrichtigung wenn sich der Markt
wendet. […] Speicher auch immer den Chat in Git-hup und ziehe den
Kontext draus."

## Klärungsfragen und Antworten

| Frage | Antwort |
|-------|---------|
| Instrumente | Major Forex Pairs + Gold (XAUUSD) |
| Datenquelle | Über den vorhandenen `tradingview-mcp` Server |
| Push-Kanal | E-Mail |
| Reversal-Signale | Alle klassischen + Nur Price Action + Smart Money Concepts |

## Umgesetzte Änderungen

### 1. Config auf 1H-Fokus (`config.yaml`)

- Symbols: `XAUUSD, EURUSD, GBPUSD, USDJPY, AUDUSD, USDCAD`
- Timeframes: `trend=4h`, `entry=1h`
- Scheduler: 15 min Polling (4 Ticks pro 1H-Bar)
- Neuer Detektor `reversal` in `strategy.detectors`
- `notifications.channel = email`
- Neu: `notifications.send_reversals` und
  `notifications.reversal_min_confidence`

### 2. Reversal-Detektor (`src/analysis/reversal_detector.py`)

Baut auf dem TradingView-Snapshot auf (kein OHLC-Verlauf verfügbar) und
gewichtet 9 Musterhinweise auf einen 0..1-Konfidenz-Score:

- **Klassisch:** Engulfing (Body ≥ 70 %), Pin Bar, Doji @ S/R
- **Price Action:** RSI-Extreme, MACD-Cross, BB-Extremwert
- **SMC:** Liquidity Sweep (Docht durch S/R, Close zurück),
  CHoCH (Change of Character), MTF-Konflikt zwischen 1H und höherem TF

Der Detektor lässt sich nie ohne Grund feuern: bei fehlenden Daten
liefert er `confidence=0` mit Warning; bei nahezu gleicher bull/bear-
Wichtung skipped er und meldet „Mixed reversal signals".

### 3. E-Mail-Notifier (`src/notify/email.py`)

- SMTP via stdlib `smtplib`, Ports 465 (SSL), 587 (STARTTLS), 25 (plain)
- Neue Env-Vars: `EMAIL_SMTP_HOST/PORT/USER/PASSWORD/FROM/TO`
- Retries via `tenacity` (3 Versuche, exponentiell)
- Neue Methode `reversal(r)` liefert Betreff mit Symbol, Richtung und
  Konfidenz, Body mit Mustern, Entry-Preis, Invalidation und Target
- Ohne SMTP-Credentials: warnt und wird zum No-Op — Paper-Betrieb
  bleibt funktionsfähig

### 4. Notifier-Factory (`src/notify/__init__.py`)

`build_notifier(cfg)` wählt Kanal (`email` / `pushover` / `none`) und
gibt den passenden Notifier zurück. `main.py` konsumiert nur noch die
Factory — Kanalwechsel per `config.yaml`, kein Codeeingriff mehr.

### 5. Dashboard weiß/schwarz (`src/dashboard/server.py`)

- Farb-Palette: nur `#ffffff`, `#000000`, zwei Graustufen für Trennlinien
- Regime-/Direction-Badges umgemünzt auf Border-/Invert-Stile
  (kein Rot/Grün — Info kommt aus Fett/Unterstrich/Border-Style)
- Neuer Bereich **„Wende-Radar (1H)"** oben — pro Symbol mit einer
  Reversal-Karte, Bullish invertiert (schwarz auf weiß),
  Bearish doppelt-umrahmt in weiß mit Unterstrich
- Symbol-Tabelle bekommt eine „Wende"-Spalte
- Deutschsprachige Labels

### 6. Chat-Log (`chat_log/`)

- `chat_log/README.md` erklärt die Konvention
- Diese Datei dokumentiert die Initial-Session
- `src/chat_context.py` lädt den Log für spätere Sessions

### 7. Tests (`tests/`)

- `tests/test_reversal_detector.py` — 9 Fälle inklusive Pin Bar,
  Liquidity Sweep, CHoCH und „mixed signals"
- `tests/test_email_notifier.py` — SMTP-Mock, Env-Var-Handling

## Was bewusst nicht angefasst wurde

- MT5-Broker-Pfad (Windows-only) — bleibt für zukünftige Live-Umstellung
- Legacy Pushover-Notifier — bleibt als alternativer Kanal per Config
- Bestehende Krypto-Symbol-Presets (in `data.tradingview_exchanges`)
  bleiben stehen, werden aber nicht mehr geladen weil aus `symbols:`
  entfernt

## Nächste Schritte (offen)

- LLM-Scout-Loop, die bei einer Wende mit `confidence ≥ 0.7`
  automatisch einen kurzen Kontext-Report schickt
- Session-Filter — nur London/NY-Overlap für FX, damit weniger
  Nacht-Noise-Signale
- Backtester für den Reversal-Detektor mit den TradingView-MCP
  `backtest_strategy`-Tools
