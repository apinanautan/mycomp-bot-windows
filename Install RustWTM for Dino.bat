@echo off
setlocal
powershell.exe -NoProfile -File "%~dp0scripts\Install-RustWTM.ps1" %*
set "RC=%errorlevel%"
if not "%RC%"=="0" echo RustWTM preparation failed. Review the error above.
pause
exit /b %RC%
