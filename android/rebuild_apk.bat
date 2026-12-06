@echo off
setlocal
rem Rebuilds the phone app when the Android SDK is already installed (no license step).
cd /d "%~dp0"
if exist BUILD_RESULT.txt del /q BUILD_RESULT.txt
set PY=python
if exist "..\.venv\Scripts\python.exe" set PY="..\.venv\Scripts\python.exe"
%PY% build_apk.py > build_apk.log 2>&1
timeout /t 5
