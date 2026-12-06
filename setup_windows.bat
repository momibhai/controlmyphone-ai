@echo off
setlocal
cd /d "%~dp0"
echo ================================================
echo   ControlMyPhone AI - Windows setup
echo ================================================
echo.

where py >nul 2>nul
if %errorlevel%==0 (set PY=py) else (set PY=python)
%PY% --version >nul 2>nul
if not %errorlevel%==0 (
  echo [FIX] Python not found. Install it from https://www.python.org/downloads/
  echo       and tick "Add python.exe to PATH" during install.
  pause
  exit /b 1
)

rem Install into a private .venv so your other Python projects are not touched
if not exist ".venv\Scripts\python.exe" (
  echo Creating a private Python environment in .venv ...
  %PY% -m venv .venv
)
set VPY=%~dp0.venv\Scripts\python.exe

echo Installing ControlMyPhone AI...
"%VPY%" -m pip install --upgrade pip >nul
"%VPY%" -m pip install -e .
if not %errorlevel%==0 (
  echo [FIX] Install failed - see the messages above.
  pause
  exit /b 1
)

echo.
echo Opening the setup page in your browser...
echo (keep this window open until you finish)
"%VPY%" -m controlmyphone setup
pause
