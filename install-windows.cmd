@echo off
setlocal
title Clippiz Installer

set "RC=1"
if exist "%~dp0install-windows.ps1" (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install-windows.ps1" %*
    set "RC=%ERRORLEVEL%"
) else (
    powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $script=Join-Path $env:TEMP 'clippiz-install-windows.ps1'; Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install-windows.ps1' -OutFile $script; & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $script; exit $LASTEXITCODE"
    set "RC=%ERRORLEVEL%"
)

echo.
if not "%RC%"=="0" (
    echo Clippiz installation failed ^(exit code %RC%^).
) else (
    echo Clippiz installation finished.
)
echo.
pause
exit /b %RC%
