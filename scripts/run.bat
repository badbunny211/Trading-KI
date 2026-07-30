@echo off
REM Trading-KI - Ein-Klick-Start fuer Windows.
REM
REM Legt beim ersten Aufruf ein Python-venv an, installiert die Requirements,
REM kopiert die .env-Vorlage (falls noch keine da ist) und startet die App.
REM Das Dashboard oeffnet sich automatisch im Standard-Browser.
REM
REM Verwendung:
REM   scripts\run.bat            - Start
REM   scripts\run.bat --reset    - venv neu aufbauen

setlocal ENABLEDELAYEDEXPANSION

cd /d "%~dp0.."
set ROOT=%cd%
set VENV=%ROOT%\.venv

if "%1"=="--reset" (
    echo -^> entferne bestehendes venv
    rmdir /s /q "%VENV%"
)

where python >nul 2>nul
if errorlevel 1 (
    echo X python nicht gefunden - bitte Python 3.10+ installieren:
    echo   https://www.python.org/downloads/
    exit /b 1
)

if not exist "%VENV%" (
    echo -^> lege virtuelles Environment an unter %VENV%
    python -m venv "%VENV%"
)

call "%VENV%\Scripts\activate.bat"

echo -^> aktualisiere pip
python -m pip install --upgrade pip --quiet

echo -^> installiere Requirements
python -m pip install -r requirements.txt --quiet
if errorlevel 1 (
    echo   ^(fallback: installiere Kern-Pakete ohne pandas-ta^)
    findstr /v /b "pandas-ta" requirements.txt > "%TEMP%\requirements_min.txt"
    python -m pip install -r "%TEMP%\requirements_min.txt" --quiet
)

if not exist "%ROOT%\.env" (
    echo -^> .env fehlt - kopiere aus .env.example
    copy "%ROOT%\.env.example" "%ROOT%\.env" >nul
    echo   ! Bitte %ROOT%\.env oeffnen und EMAIL_SMTP_* eintragen,
    echo     sonst laeuft die App im Paper-Modus ohne Push-Benachrichtigung.
)

echo -^> starte Trading-KI - Dashboard: http://127.0.0.1:8080/
python -m src.main
