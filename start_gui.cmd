@echo off
setlocal

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" ^
  -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden ^
  -File "%~dp0scripts\stop_gui.ps1"
if errorlevel 1 (
  echo Local GUI could not stop.
  pause
  exit /b 1
)

"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" ^
  -NoLogo -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden ^
  -File "%~dp0scripts\start_gui.ps1"

if errorlevel 1 (
  echo Local GUI could not start.
  echo Check that .venv\Scripts\python.exe exists and dependencies are installed.
  pause
  exit /b 1
)

exit /b 0
