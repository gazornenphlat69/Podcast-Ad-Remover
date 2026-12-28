@echo off
REM Runs every test (about 3 minutes).
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run install.ps1 first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install -q "pytest>=8"
".venv\Scripts\python.exe" -m pytest %*
echo.
pause
