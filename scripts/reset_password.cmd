@echo off
setlocal

set "PROJECT_ROOT=%~dp0.."
set "PYTHON=%PROJECT_ROOT%\.venv\Scripts\python.exe"

if not exist "%PYTHON%" (
  echo Project Python environment is missing. Install dependencies from README.
  pause
  exit /b 1
)

pushd "%PROJECT_ROOT%"
if errorlevel 1 (
  echo Could not open the project directory.
  pause
  exit /b 1
)

"%PYTHON%" -m telegram_knowledge_base reset-password
set "EXIT_CODE=%ERRORLEVEL%"
popd

echo.
pause
exit /b %EXIT_CODE%
