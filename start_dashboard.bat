@echo off
setlocal
cd /d "%~dp0"

set REPO=C:\Users\Trader\Documents\GitHub\ORB-trading-Bot
set PY=%REPO%\.venv\Scripts\python.exe

if not exist "%PY%" (
  echo Run Install-ORB-Bot.bat in ORB-trading-Bot first.
  pause
  exit /b 1
)

echo Linking local NQ data into bot repo ...
"%PY%" link_data.py
if errorlevel 1 pause & exit /b 1

echo.
echo Starting ORB HUD at http://127.0.0.1:8080
echo Local replay CSV: data\MNQ_5m_RTH_local.csv
echo Press Ctrl+C to stop.
echo.

cd /d "%REPO%"
"%PY%" scripts\run_dashboard.py --host 127.0.0.1 --port 8080