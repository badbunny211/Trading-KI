# Trading-KI im Browser öffnen — Schritt für Schritt

Die App läuft **lokal auf deinem Rechner**. Der Dashboard-Server bindet
an `127.0.0.1:8080` — das ist reine Local-Loopback, keine Cloud, kein
externer Zugriff. Dein Browser öffnet nach dem Start automatisch die
Seite.

## Voraussetzungen

- **Python 3.10 oder neuer** — Check mit `python3 --version`
  - macOS: kommt mit XCode Command Line Tools, sonst
    [python.org](https://www.python.org/downloads/)
  - Windows: [python.org](https://www.python.org/downloads/) — beim
    Installer **„Add Python to PATH"** ankreuzen
  - Linux: `sudo apt install python3 python3-venv` (Debian/Ubuntu)
- **Git**, falls du den Repo noch nicht geklont hast
- **E-Mail-Konto mit SMTP** (Gmail geht am einfachsten)

## macOS / Linux

```bash
git clone https://github.com/badbunny211/Trading-KI.git
cd Trading-KI
git checkout claude/trading-chart-analysis-app-tegis9
./scripts/run.sh
```

Das Skript:
1. legt `.venv/` an
2. installiert die Requirements
3. kopiert `.env.example` → `.env` (falls nicht vorhanden)
4. startet die App
5. **öffnet http://127.0.0.1:8080/ automatisch im Browser**

Beim ersten Start noch schnell die SMTP-Zugangsdaten in `.env` eintragen
(siehe unten), dann `./scripts/run.sh` nochmal ausführen.

## Windows

```cmd
git clone https://github.com/badbunny211/Trading-KI.git
cd Trading-KI
git checkout claude/trading-chart-analysis-app-tegis9
scripts\run.bat
```

Falls Windows meckert dass Skripte nicht ausgeführt werden dürfen:
Rechtsklick auf `run.bat` → Eigenschaften → „Zulassen" bei
Sicherheit → Übernehmen.

## E-Mail (SMTP) einrichten

Öffne `.env` und trage ein:

```
EMAIL_SMTP_HOST=smtp.gmail.com
EMAIL_SMTP_PORT=465
EMAIL_SMTP_USER=deine.adresse@gmail.com
EMAIL_SMTP_PASSWORD=DEIN_APP_PASSWORT
EMAIL_FROM=deine.adresse@gmail.com
EMAIL_TO=deine.adresse@gmail.com
```

**Wichtig für Gmail:** benutze kein Login-Passwort, sondern ein
**App-Passwort** (16 Zeichen, ohne Leerzeichen). Erstellen unter
https://myaccount.google.com/apppasswords (Zwei-Faktor muss an sein).

Andere Provider:

| Provider   | Host                  | Port | Verschlüsselung |
|------------|-----------------------|------|-----------------|
| Gmail      | smtp.gmail.com        | 465  | SSL             |
| Outlook    | smtp.office365.com    | 587  | STARTTLS        |
| GMX        | mail.gmx.net          | 465  | SSL             |
| Web.de     | smtp.web.de           | 587  | STARTTLS        |
| Yahoo      | smtp.mail.yahoo.com   | 465  | SSL             |

Ohne SMTP-Zugangsdaten läuft die App trotzdem im Paper-Modus — nur
ohne Push-Benachrichtigung. Auf dem Dashboard siehst du die Wenden dann
im **„Wende-Radar"**-Panel oben.

## Ports und Firewall

- Standardport ist **8080**. Falls belegt: `config.yaml` →
  `dashboard.port: 8090` (oder eine andere freie Zahl).
- Es öffnet sich **kein Netzwerkport** — die Bindung an `127.0.0.1`
  bedeutet, nur dein eigener Rechner erreicht das Dashboard. Andere im
  gleichen WLAN sehen nichts.
- Willst du das Dashboard von einem anderen Gerät im gleichen Netz
  erreichen, setze `dashboard.host: 0.0.0.0`. **Wichtig:** dann liegt
  das Dashboard offen im lokalen Netz — nur wenn du dem vertraust.

## Was das Dashboard zeigt

Oben rechts: der **Auto-Trading-Schalter** (bleibt bewusst AUS bis alle
vier Live-Türen offen sind, siehe README), **Kill-Switch-Reset** und
**NOT-STOPP**.

Vier KPI-Karten: Equity, offene Positionen, Kill-Switch-Status,
Auto-Trading-Modus.

**Wende-Radar (1H)** — pro Symbol mit aktiver Wende-Erkennung eine
Karte:
- Bullische Wende: schwarze Karte, weiße Schrift, ↑
- Bearische Wende: weiße Karte, doppelter Rahmen, ↓
- Prozentzahl rechts = Konfidenz des Reversal-Detektors

**Chart-Read je Symbol** — Tabelle mit Regime, Richtung, Konfidenz,
Preis, Entry/SL/TP-Levels, R:R und dem Wende-Signal falls aktiv.

**Signal-Feed** — chronologische Liste der scharfen Signale.
**Ereignis-Log** — Kill-Switch, Guards, Errors.

## Stoppen

Im Terminal `Ctrl-C` drücken. Der Scheduler räumt sauber ab, das
Trade-Journal (`logs/trades.jsonl`) bleibt erhalten.

## Wenn etwas nicht startet

- **„python: command not found"** — installiere Python 3.10+.
- **„No module named 'src'"** — du bist nicht im Repo-Root. Wechsle
  ins Verzeichnis `Trading-KI/` und starte das Skript von dort.
- **Port 8080 belegt** — `lsof -i :8080` (macOS/Linux) bzw.
  `netstat -ano | findstr :8080` (Windows) zeigt den blockierenden
  Prozess. Alternativ Port in `config.yaml` ändern.
- **Browser öffnet sich nicht automatisch** — öffne
  http://127.0.0.1:8080/ manuell. Ist normal auf headless-Servern.
- **E-Mails kommen nicht an** — Log ansehen, meist ist es das
  falsche App-Passwort. Bei Gmail: 2FA muss aktiv sein.

## Update

```bash
cd Trading-KI
git pull
./scripts/run.sh --reset       # baut venv neu, falls Deps sich änderten
```

Windows: `scripts\run.bat --reset`
