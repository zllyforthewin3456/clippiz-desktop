@echo off
setlocal
title Clippiz Installer

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
    echo Clippiz installation failed ^(exit code %RC%^).
) else (
    echo Clippiz installation finished.
)
echo.
pause
exit /b %RC%
