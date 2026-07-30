# Chat Log

Alle Konversationen zwischen dir und der Claude-Session, die diesen Repo
erweitert, landen als Markdown-Dateien in diesem Verzeichnis. Das dient
zwei Zwecken:

1. **Kontext-Kontinuität.** Neue Claude-Sessions starten kalt, ohne
   Erinnerung an vorherige Wünsche. Der Log wird zu Beginn geladen und
   liefert die relevanten Präferenzen, Muster und Entscheidungen aus
   früheren Sessions.
2. **Nachvollziehbarkeit.** Jede Anpassung am Trading-System hat einen
   dokumentierten Grund. Wenn in drei Monaten unklar ist, warum ein
   Detektor so parametrisiert ist wie er ist, steht die Antwort im Chat-Log.

## Datei-Konvention

    chat_log/YYYY-MM-DD-<slug>.md

Beispiele:
- `chat_log/2026-07-28-initial-build.md`
- `chat_log/2026-08-14-add-silver-and-sessions.md`

## Struktur einer Chat-Datei

```markdown
# 2026-07-28 · Initial Build

**User:** [was der User gesagt hat]

**Claude:** [was Claude entschieden/gebaut hat, mit Datei-Referenzen]

**User:** [Follow-up]

**Claude:** [Antwort]
```

## Programmatischer Zugriff

`src/chat_context.py` liest alle Dateien in diesem Verzeichnis und stellt
sie als `ChatContext`-Objekt bereit — nach Datum sortiert, das jüngste
zuerst. Der Content ist beim Trading-Betrieb nicht aktiv (keine LLM-
Inferenz), aber die Datei-Liste taucht im Dashboard-Footer auf und dient
als Anker für spätere Erweiterungen (z. B. LLM-Scout, siehe Roadmap).

## Nichts Sensibles hier ablegen

Der Log ist committet und pushbar. **Keine Broker-Zugangsdaten, keine
API-Keys, keine E-Mail-Passwörter.** Solche Werte gehören in `.env`
(git-ignored). Wenn der Chat sensible Details enthält, redigiere sie
bevor du committest.
