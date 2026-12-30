@echo off
setlocal
cd /d "%~dp0"
echo Switch to Endfield in 20 seconds. This will prepare three high waves.
echo Start recording, then press F6 once after preparation. NumPad 0 cancels.
python.exe -u ArmSession.py --once "actions\high-wave.json" --repeat 3 --cue
if errorlevel 1 (
  echo Playback stopped. No additional take will be requested.
  pause
  exit /b 1
)
exit /b 0
