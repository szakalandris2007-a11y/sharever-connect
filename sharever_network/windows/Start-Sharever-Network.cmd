@echo off
rem Starts the Sharever Network prototype as administrator.
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath cmd.exe -ArgumentList '/k cd /d \"%~dp0\" && \"%~f0\"'"
  exit /b
)
cd /d "%~dp0"
if not exist wintun.dll powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Setup-Wintun.ps1" || exit /b 1
sharever-netd.exe up %*
