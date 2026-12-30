@echo off
setlocal
title Sharever kozos LAN (proba)
cd /d "%~dp0"
if not exist "%~dp0sharever-netd.exe" goto :unzip
if not exist "%~dp0Setup-Wintun.ps1" goto :unzip
net session >nul 2>&1
if errorlevel 1 (
  set "SELF=%~f0"
  powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath $env:SELF"
  exit /b
)
if not exist "%~dp0wintun.dll" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Setup-Wintun.ps1"
if not exist "%~dp0wintun.dll" (
  echo Nem sikerult letolteni a halozati kartya drivert. Van internet?
  pause
  exit /b 1
)
rem Its own key and port, so it runs beside Sharever Connect without touching it.
set "SHAREVER_NETWORK_HOME=%LOCALAPPDATA%\Sharever LAN proba"
set "RELAY=--relay="
rem kozvetito.txt holds relay tickets for these PCs only.
if exist "%~dp0kozvetito.txt" set RELAY=--ticket-file "%~dp0kozvetito.txt"
"%~dp0sharever-netd.exe" up --mode lan --port 51899 %RELAY% %*
echo.
echo A kozos LAN leallt.
pause
exit /b
:unzip
echo Elobb csomagold ki a teljes ZIP-et egy mappaba, es onnan inditsd.
pause
