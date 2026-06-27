@echo off
setlocal
cd /d "%~dp0"

for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "(Get-Content -LiteralPath 'paths.json' -Raw | ConvertFrom-Json).orb_bot_root"`) do set "ORB_ROOT=%%P"
set "PY=%ORB_ROOT%\.venv\Scripts\python.exe"

if not exist "%PY%" (
  echo Edit paths.json and install ORB-trading-Bot first.
  pause
  exit /b 1
)

echo.
echo ============================================
echo   ORB Replay HUD — LAN mode
echo ============================================
echo   Others on your Wi-Fi can open:
echo   http://YOUR-PC-IP:8090
echo.
echo   Find your IP:  ipconfig  ^(IPv4 Address^)
echo   Windows Firewall may ask to allow Python — click Allow.
echo.

for /f "usebackq delims=" %%I in (`powershell -NoProfile -Command "(Get-NetIPAddress -AddressFamily IPv4 ^| Where-Object { $_.IPAddress -notlike '127.*' -and $_.PrefixOrigin -ne 'WellKnown' } ^| Select-Object -First 1).IPAddress"`) do echo   Try: http://%%I:8090
echo.

start "" "http://127.0.0.1:8090"
"%PY%" -m replay_hud.server --host 0.0.0.0 --port 8090
pause