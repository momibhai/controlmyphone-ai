@echo off
setlocal
rem Builds dist\ControlMyPhone.exe - a single file that needs no Python on the user's PC.
cd /d "%~dp0.."
echo ================================================
echo   Building ControlMyPhone.exe
echo ================================================
if not exist dist mkdir dist
if exist dist\BUILD_DONE.txt del /q dist\BUILD_DONE.txt

where py >nul 2>nul
if %errorlevel%==0 (set PY=py) else (set PY=python)
if not exist ".venv\Scripts\python.exe" %PY% -m venv .venv
set VPY=%cd%\.venv\Scripts\python.exe

"%VPY%" -m pip install --upgrade pip >nul
"%VPY%" -m pip install -e . pyinstaller
if not %errorlevel%==0 goto :fail

set ASSETS=
if exist src\controlmyphone\assets\ControlMyPhone.apk set ASSETS=--add-data "src\controlmyphone\assets;controlmyphone\assets"
"%VPY%" -m PyInstaller --noconfirm --clean --onefile --name ControlMyPhone ^
  --icon packaging\icon.ico %ASSETS% ^
  --collect-submodules controlmyphone --collect-submodules zeroconf --copy-metadata mcp ^
  --hidden-import mcp.server.mcpserver ^
  packaging\controlmyphone_entry.py > build_exe.log 2>&1
if not %errorlevel%==0 goto :fail

echo.
echo Testing the new app...
dist\ControlMyPhone.exe --version >> build_exe.log 2>&1
echo OK > dist\BUILD_DONE.txt
echo.
echo DONE: %cd%\dist\ControlMyPhone.exe
timeout /t 10
exit /b 0

:fail
echo FAILED > dist\BUILD_DONE.txt
echo Build failed - see build_exe.log
timeout /t 30
exit /b 1
