@echo off
setlocal
cd /d "%~dp0"

set PY=C:\Users\Trader\Documents\GitHub\ORB-trading-Bot\.venv\Scripts\python.exe
if not exist "%PY%" (
  echo Run Install-ORB-Bot.bat in the ORB-trading-Bot folder first.
  pause
  exit /b 1
)

"%PY%" check_setup.py
if errorlevel 1 pause & exit /b 1

echo.
echo === ORB Replay ===
"%PY%" run_replay.py %*
echo.
pause