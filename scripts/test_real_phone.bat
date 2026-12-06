@echo off
setlocal
cd /d "%~dp0.."
echo ================================================
echo   ControlMyPhone AI - real phone test
echo ================================================
if exist e2e_results\DONE del /q e2e_results\DONE

where py >nul 2>nul
if %errorlevel%==0 (set PY=py) else (set PY=python)
if not exist ".venv\Scripts\python.exe" (
  echo Creating private environment .venv ...
  %PY% -m venv .venv
)
set VPY=%cd%\.venv\Scripts\python.exe
"%VPY%" -m pip show controlmyphone-ai >nul 2>nul
if not %errorlevel%==0 (
  echo Installing ControlMyPhone AI into .venv ...
  "%VPY%" -m pip install --upgrade pip >nul
  "%VPY%" -m pip install -e .
)
echo.
"%VPY%" scripts\e2e_real_phone.py
echo.
echo Results saved in the e2e_results folder.
timeout /t 15
