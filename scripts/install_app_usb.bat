@echo off
REM ControlMyPhone AI - install the phone app over USB (adb).
REM Works even when the phone says "App not installed" / "unverified developer",
REM because Android always allows installs from your own computer via adb.
setlocal
title ControlMyPhone AI - install phone app
echo.
echo  ControlMyPhone AI - phone app installer
echo  ---------------------------------------
echo  Phone USB cable se laga ho aur USB debugging ON ho.
echo.

set "ADB="
for %%P in (
  "%USERPROFILE%\.controlmyphone\platform-tools\adb.exe"
  "%USERPROFILE%\.phone-bridge\platform-tools\adb.exe"
  "%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"
  "C:\platform-tools\adb.exe"
  "%USERPROFILE%\platform-tools\adb.exe"
  "%USERPROFILE%\Downloads\platform-tools\adb.exe"
) do if not defined ADB if exist %%P set "ADB=%%~P"
if not defined ADB for /f "delims=" %%A in ('where adb 2^>nul') do if not defined ADB set "ADB=%%A"
if not defined ADB (
  echo  adb nahi mila. Pehle setup_windows.bat ya ControlMyPhone-Windows.exe chalayein.
  pause & exit /b 1
)
echo  adb: %ADB%

set "APK=%TEMP%\ControlMyPhone.apk"
echo  App download ho rahi hai...
curl -L -s -o "%APK%" https://github.com/momibhai/controlmyphone-ai/releases/latest/download/ControlMyPhone.apk
if errorlevel 1 (echo  Download fail. Internet check karein. & pause & exit /b 1)

"%ADB%" start-server >nul 2>&1
echo  Phone par install ho rahi hai (phone par koi prompt aaye to Allow karein)...
"%ADB%" install -r "%APK%"
if errorlevel 1 (
  echo.
  echo  Install fail hua. Upar ka error screenshot bhej dein.
  pause & exit /b 1
)
"%ADB%" shell monkey -p dev.webmair.controlmyphone -c android.intent.category.LAUNCHER 1 >nul 2>&1
echo.
echo  Ho gaya! Phone par ControlMyPhone AI khul gayi hai.
echo  Ab "Turn on" dabayein aur Accessibility mein ControlMyPhone AI ON karein.
echo.
pause
