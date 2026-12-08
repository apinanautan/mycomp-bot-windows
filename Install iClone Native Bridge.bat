@echo off
setlocal
title Install optional iClone Native Bridge
if not exist "%~dp0scripts\Install-iClone-Native-Bridge.ps1" (
  echo Extract the complete preview ZIP first.
  pause
  exit /b 1
)
powershell.exe -NoProfile -File "%~dp0scripts\Install-iClone-Native-Bridge.ps1" %*
set "RC=%errorlevel%"
if not "%RC%"=="0" echo Installation did not complete. Review the error above. For Program Files, administrator permission may be required.
pause
exit /b %RC%
