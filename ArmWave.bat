@echo off
setlocal
cd /d "%~dp0"
echo ActionMod - Switch to the game within 20 seconds.
python.exe -u ArmSession.py --once "actions\high-wave.json"
if errorlevel 1 (
  echo Playback stopped. Check the message above before retrying.
  pause
  exit /b 1
)
exit /b 0
