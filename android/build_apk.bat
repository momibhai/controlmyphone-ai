@echo off
setlocal
rem ONE CLICK: builds the Easy Mode phone app, rebuilds ControlMyPhone.exe with it inside,
rem and opens the setup page. First run downloads Java + Android build tools (~400 MB)
rem and ACCEPTS the Android SDK license on your behalf.
cd /d "%~dp0"
if exist BUILD_RESULT.txt del /q BUILD_RESULT.txt
set PY=
if exist "..\.venv\Scripts\python.exe" set PY="..\.venv\Scripts\python.exe"
if not defined PY (where py >nul 2>nul && set PY=py)
if not defined PY set PY=python
echo Building the ControlMyPhone AI phone app... (first time takes 5-10 minutes)
%PY% build_apk.py --accept-licenses > build_apk.log 2>&1
findstr /c:"OK" BUILD_RESULT.txt >nul 2>nul
if not %errorlevel%==0 (
  echo App build FAILED - see android\build_apk.log
  timeout /t 30
  exit /b 1
)
echo Phone app ready. Building ControlMyPhone.exe with the app inside...
call "%~dp0..\packaging\build_windows_exe.bat"
echo Starting ControlMyPhone AI...
start "" "%~dp0..\dist\ControlMyPhone.exe"
