@echo off
cd /d "%~dp0"
set PY=C:\Users\Trader\Documents\GitHub\ORB-trading-Bot\.venv\Scripts\python.exe
echo === Replaying open issue-bank sessions ===
"%PY%" run_replay.py --verify-bank %*
pause