@echo off
setlocal
rem Runs the real-phone MCP test against the one-file dist\ControlMyPhone.exe
cd /d "%~dp0.."
if exist e2e_results\DONE del /q e2e_results\DONE
set CONTROLMYPHONE_CMD=%cd%\dist\ControlMyPhone.exe
".venv\Scripts\python.exe" scripts\e2e_real_phone.py
timeout /t 10
