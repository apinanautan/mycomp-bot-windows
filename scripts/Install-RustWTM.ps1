# Install only the pinned upstream wtm.exe into Dino's own optional-tools.
# ZIP and CLI digests were checked against the attested RustWTM v0.41.5 release.
[CmdletBinding(SupportsShouldProcess=$true)]
param([string]$DataDirectory, [string]$VerifiedZip)
$ErrorActionPreference = 'Stop'
$version = 'v0.41.5'
$zipHash = '27b49d32c90888f424edbc40caf179b30a6c4c36ab7b0eab968ed46dcad3cb4f'
$exeHash = 'fcb828dc4afec3bdfb663caffa78b890deb379e2bcd74f9c4f32b53a8e42a765'
if (-not [Environment]::Is64BitOperatingSystem) { throw 'RustWTM requires supported Windows x64' }
$arch = $env:PROCESSOR_ARCHITEW6432
if (-not $arch) { $arch = $env:PROCESSOR_ARCHITECTURE }
if ($arch -ne 'AMD64') { throw 'This pinned release has only been reviewed for Windows x64' }
if (-not $DataDirectory) {
    $DataDirectory = if ($env:MYCOMP_DATA_DIR) { $env:MYCOMP_DATA_DIR } else { Join-Path $env:LOCALAPPDATA 'MyComp Bot' }
}
if (-not [IO.Path]::IsPathRooted($DataDirectory)) { throw 'Use an absolute Dino data directory' }
$target = Join-Path ([IO.Path]::GetFullPath($DataDirectory)) "optional-tools\rustwtm\$version"
$exe = Join-Path $target 'wtm.exe'
if (Test-Path -LiteralPath $exe) {
    if ((Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash -ne $exeHash) { throw 'Existing CLI differs; do not overwrite it' }
    Write-Output 'Verified RustWTM CLI is already present.'
    return
}
if (-not $PSCmdlet.ShouldProcess($target, 'Prepare verified read-only RustWTM CLI')) { return }
$ownedZip = -not $VerifiedZip
$zip = if ($ownedZip) { Join-Path $env:TEMP ("dino-rustwtm-"+[Guid]::NewGuid().ToString('N')+".zip") } else { $VerifiedZip }
$staged = $null
try {
    if ($ownedZip) {
        & curl.exe --fail --location --silent --show-error --max-time 180 --max-filesize 55000000 --output $zip 'https://github.com/RustWTM/RustWTM/releases/download/v0.41.5/rustwtm-x86_64-pc-windows-msvc.zip'
        if ($LASTEXITCODE) { throw 'RustWTM download failed' }
    }
    if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $zipHash) { throw 'RustWTM ZIP digest mismatch' }
    New-Item -ItemType Directory -Path $target -Force | Out-Null
    # Extract the one reviewed executable, not the GUI, service, scripts, or entire ZIP.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [IO.Compression.ZipFile]::OpenRead((Resolve-Path -LiteralPath $zip).Path)
    try {
        $entries = @($archive.Entries | Where-Object { $_.FullName -ceq 'wtm.exe' })
        if ($entries.Count -ne 1 -or $entries[0].Length -ne 4829184) { throw 'Unexpected RustWTM archive layout' }
        $staged = Join-Path $target ('.wtm-'+[Guid]::NewGuid().ToString('N')+'.tmp')
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entries[0],$staged,$false)
    } finally { $archive.Dispose() }
    if ((Get-FileHash -LiteralPath $staged -Algorithm SHA256).Hash -ne $exeHash) { throw 'CLI digest mismatch' }
    [IO.File]::Move($staged,$exe)
    Write-Output "Prepared verified read-only CLI: $exe"
} finally {
    if ($staged -and (Test-Path -LiteralPath $staged)) { Remove-Item -LiteralPath $staged -Force }
    if ($ownedZip -and (Test-Path -LiteralPath $zip)) { Remove-Item -LiteralPath $zip -Force }
}
Write-Output 'No service, process control, credentials or AI client configuration changed.'
