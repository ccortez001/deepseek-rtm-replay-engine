@echo off
setlocal
cd /d "%~dp0"

set PY=C:\Users\Trader\Documents\GitHub\ORB-trading-Bot\.venv\Scripts\python.exe
if not exist "%PY%" (
  echo ORB bot venv not found. Run Install-ORB-Bot.bat in the GitHub clone first.
  exit /b 1
)

echo === Step 1: Convert NQ 1m data to 5m RTH CSV ===
"%PY%" convert_nq_data.py
if errorlevel 1 exit /b 1

echo.
echo === Step 2: Smoke test replay (2024 only) ===
"%PY%" run_replay.py --start 2024-01-01 --end 2024-12-31
if errorlevel 1 exit /b 1

echo.
echo === Step 3: Full replay (all history) ===
"%PY%" run_replay.py
echo Done. Results in results\