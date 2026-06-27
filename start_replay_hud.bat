@echo off
setlocal
cd /d "%~dp0"

for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "(Get-Content -LiteralPath 'paths.json' -Raw | ConvertFrom-Json).orb_bot_root"`) do set "ORB_ROOT=%%P"
set "PY=%ORB_ROOT%\.venv\Scripts\python.exe"

if not exist "%PY%" (
  echo.
  echo Python venv not found:
  echo   %PY%
  echo.
  echo 1. Clone ORB-trading-Bot
  echo 2. Run Install-ORB-Bot.bat inside that repo
  echo 3. Edit paths.json - set orb_bot_root to your repo path
  echo.
  pause
  exit /b 1
)

if not exist "data\MNQ_5m_RTH_local.csv" (
  echo Missing data\MNQ_5m_RTH_local.csv
  echo Copy it into the data\ folder or run convert_nq_data.py
  pause
  exit /b 1
)

echo.
echo ============================================
echo   ORB Replay HUD
echo   http://127.0.0.1:8090
echo ============================================
echo   Keep this console open while you replay.
echo   Space = play/pause   PageUp/Down = prev/next day
echo   Ctrl+C = stop server
echo.

start "" "http://127.0.0.1:8090"
"%PY%" -m replay_hud.server --host 127.0.0.1 --port 8090
pause