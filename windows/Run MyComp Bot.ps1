[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Get-Command python -ErrorAction SilentlyContinue
if (-not $python) { $python = Get-Command py -ErrorAction SilentlyContinue }
if (-not $python) {
  Write-Host 'Python 3.11 or later is required. Install it from https://www.python.org/downloads/windows/.' -ForegroundColor Red
  exit 1
}

$venv = Join-Path $root '.venv'
$venvPython = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path $venvPython)) {
  & $python.Source -m venv $venv
}
# The fresh installer and managed updater use the same verified backend.
Push-Location $root
try {
  & $venvPython -c "from pathlib import Path; import sys; from windows.app_update import install_dependencies; install_dependencies(Path.cwd(), sys.stdout)"
  if ($LASTEXITCODE -ne 0) { throw 'Dino dependency installation failed; see output above.' }
} finally {
  Pop-Location
}
& $venvPython (Join-Path $PSScriptRoot 'MyCompBot.py')
