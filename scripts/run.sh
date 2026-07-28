#!/usr/bin/env bash
# Trading-KI · Ein-Klick-Start für macOS und Linux.
#
# Legt beim ersten Aufruf ein Python-venv an, installiert die Requirements,
# kopiert die .env-Vorlage (falls noch keine da ist) und startet die App.
# Das Dashboard öffnet sich automatisch im Standard-Browser
# (siehe dashboard.auto_open in config.yaml).
#
# Verwendung:
#   ./scripts/run.sh          — Start
#   ./scripts/run.sh --reset  — venv neu aufbauen (bei Update-Problemen)

set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$(pwd)"
VENV="$ROOT/.venv"

if [[ "${1:-}" == "--reset" ]]; then
  echo "→ entferne bestehendes venv"
  rm -rf "$VENV"
fi

PY="${PYTHON:-python3}"
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "✗ python3 nicht gefunden — bitte Python 3.10+ installieren."
  exit 1
fi

if [[ ! -d "$VENV" ]]; then
  echo "→ lege virtuelles Environment an unter $VENV"
  "$PY" -m venv "$VENV"
fi

# shellcheck disable=SC1091
source "$VENV/bin/activate"

echo "→ aktualisiere pip"
python -m pip install --upgrade pip --quiet

echo "→ installiere Requirements"
python -m pip install -r requirements.txt --quiet || {
  echo "  (fallback: installiere Kern-Pakete ohne pandas-ta)"
  grep -v '^pandas-ta' requirements.txt | python -m pip install -r /dev/stdin --quiet
}

if [[ ! -f "$ROOT/.env" ]]; then
  echo "→ .env fehlt — kopiere aus .env.example"
  cp "$ROOT/.env.example" "$ROOT/.env"
  echo "  ⚠ Bitte $ROOT/.env oeffnen und EMAIL_SMTP_* eintragen,"
  echo "    sonst laeuft die App im Paper-Modus ohne Push-Benachrichtigung."
fi

echo "→ starte Trading-KI · Dashboard: http://127.0.0.1:8080/"
exec python -m src.main
