@echo off
setlocal
title Prepare MyComp Bot Preview
set "SCRIPT=%~dp0scripts\stage-preview.py"
if not exist "%SCRIPT%" (
  echo Extract the entire preview ZIP first.
  pause
  exit /b 1
)
where py.exe >nul 2>&1
if errorlevel 1 goto try_python
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>&1
if errorlevel 1 goto try_python
py -3 "%SCRIPT%" %*
goto result
:try_python
where python.exe >nul 2>&1
if errorlevel 1 goto missing
python -c "import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)" >nul 2>&1
if errorlevel 1 goto missing
python "%SCRIPT%" %*
goto result
:missing
echo Python 3.11+ is required. Use a working Python 3.11+ installation.
echo If you have an existing Dino virtual environment, you may run scripts\stage-preview.py using its python.exe.
pause
exit /b 1
:result
set "RC=%errorlevel%"
if not "%RC%"=="0" echo Preview preparation failed. Review the output and the updates log before retrying.
pause
exit /b %RC%
