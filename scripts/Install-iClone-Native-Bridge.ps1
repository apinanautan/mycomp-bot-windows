# Optional iClone 8 OpenPlugin. No iClone installation is required to use Dino.
[CmdletBinding(SupportsShouldProcess=$true)]
param(
    [string]$OpenPlugin,
    [string]$DataDirectory,
    [switch]$EnableWrites,
    [switch]$DiscoverOnly
)
$ErrorActionPreference = 'Stop'
if ($EnableWrites) { throw 'Native iClone writes are disabled in this stable release.' }
$repo = Split-Path $PSScriptRoot -Parent
$module = Join-Path $repo 'src\mycomp_bot_engine\iclone_native.py'
$loader = Join-Path $repo 'windows\iclone_native_openplugin\main.py'
foreach ($path in @($module,$loader)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing source: $path" }
}

# Detect installations by the actual iClone 8 executable, not a user name,
# hard-coded drive or a single Program Files path. An explicit path is supported
# for portable/custom installations and must be a real OpenPlugin directory.
function Find-ICloneOpenPlugin {
    $roots = @()
    foreach ($envName in @('ProgramW6432','ProgramFiles','ProgramFiles(x86)')) {
        $programDir = [Environment]::GetEnvironmentVariable($envName)
        if ($programDir) { $roots += (Join-Path $programDir 'Reallusion\iClone 8') }
    }
    foreach ($process in @(Get-Process -Name iClone -ErrorAction SilentlyContinue)) {
        try {
            if ($process.Path -and (Split-Path $process.Path -Leaf) -ieq 'iClone.exe') {
                $exeDir = Split-Path $process.Path -Parent
                if ((Split-Path $exeDir -Leaf) -ieq 'Bin64') {
                    $productRoot = Split-Path $exeDir -Parent
                    if ((Get-Item -LiteralPath $process.Path).VersionInfo.ProductVersion -match '^8(\.|$)') {
                        $roots += $productRoot
                    }
                }
            }
        } catch {}
    }
    foreach ($key in @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
                        'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
                        'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*')) {
        foreach ($entry in @(Get-ItemProperty -Path $key -ErrorAction SilentlyContinue)) {
            if ($entry.DisplayName -match '(?i)^iClone\s*8(\D|$)|^Reallusion\s+iClone\s*8(\D|$)' -and $entry.InstallLocation) {
                $roots += ([string]$entry.InstallLocation).Trim('"')
            }
        }
    }
    $found = @()
    foreach ($root in @($roots | Where-Object { $_ } | Sort-Object -Unique)) {
        foreach ($bin in @((Join-Path $root 'Bin64'),$root)) {
            $candidate = Join-Path $bin 'OpenPlugin'
            if ((Test-Path -LiteralPath (Join-Path $bin 'iClone.exe') -PathType Leaf) -and
                (Test-Path -LiteralPath $candidate -PathType Container)) {
                $found += (Resolve-Path -LiteralPath $candidate).Path
            }
        }
    }
    @($found | Sort-Object -Unique)
}
if (-not $OpenPlugin) {
    $candidates = @(Find-ICloneOpenPlugin)
    if ($DiscoverOnly) { $candidates; return }
    if ($candidates.Count -eq 0) {
        Write-Warning 'iClone 8 was not detected. Dino itself works without iClone. If installed elsewhere, use -OpenPlugin with its actual Bin64\OpenPlugin path.'
        return
    }
    if ($candidates.Count -gt 1) {
        $candidates | ForEach-Object { Write-Host "Detected: $_" }
        throw 'More than one iClone 8 installation was found. Specify -OpenPlugin to choose one.'
    }
    $OpenPlugin = $candidates[0]
}
$pluginRoot = (Resolve-Path -LiteralPath $OpenPlugin -ErrorAction Stop).Path
if ((Split-Path $pluginRoot -Leaf) -ine 'OpenPlugin' -or
    -not (Test-Path -LiteralPath $pluginRoot -PathType Container)) { throw 'Select the actual iClone 8 OpenPlugin directory.' }
if ($DiscoverOnly) { $pluginRoot; return }
if (-not $DataDirectory) {
    $DataDirectory = if ($env:MYCOMP_DATA_DIR) { $env:MYCOMP_DATA_DIR } else { Join-Path $env:LOCALAPPDATA 'MyComp Bot' }
}
if (-not [IO.Path]::IsPathRooted($DataDirectory)) { throw 'DataDirectory must be an absolute local path.' }
$runtime = Join-Path ([IO.Path]::GetFullPath($DataDirectory)) 'runtime\iclone-native'
$target = Join-Path $pluginRoot 'DinoNativeBridge'
if (Test-Path -LiteralPath $target) {
    # Never overwrite a plugin or change its owner write choice implicitly.
    $configPath = Join-Path $target 'bridge_config.json'
    $installedModule = Join-Path $target 'iclone_native.py'
    $installedLoader = Join-Path $target 'main.py'
    if ((Test-Path -LiteralPath $configPath -PathType Leaf) -and
        (Test-Path -LiteralPath $installedModule -PathType Leaf) -and
        (Test-Path -LiteralPath $installedLoader -PathType Leaf)) {
        $old = Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
        if (($old.runtime_root -eq $runtime) -and
            ($old.allow_write -eq [bool]$EnableWrites.IsPresent) -and
            ((Get-FileHash -LiteralPath $installedModule).Hash -eq (Get-FileHash -LiteralPath $module).Hash) -and
            ((Get-FileHash -LiteralPath $installedLoader).Hash -eq (Get-FileHash -LiteralPath $loader).Hash)) {
            Write-Output 'DinoNativeBridge is already installed with the requested configuration.'
            return
        }
    }
    throw 'DinoNativeBridge already exists with different content or settings. Close iClone, review/backup that plugin and select a safe update; this installer does not overwrite it.'
}
if (-not $PSCmdlet.ShouldProcess($target, "Install Dino Native Bridge (experimental writes enabled: $($EnableWrites.IsPresent))")) { return }
$stage = Join-Path $pluginRoot ('.DinoNativeBridge-stage-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    Copy-Item -LiteralPath $module -Destination (Join-Path $stage 'iclone_native.py')
    Copy-Item -LiteralPath $loader -Destination (Join-Path $stage 'main.py')
    $config = @{runtime_root=$runtime;allow_write=[bool]$EnableWrites.IsPresent} | ConvertTo-Json -Compress
    [IO.File]::WriteAllText((Join-Path $stage 'bridge_config.json'), $config, [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $stage -Destination $target
} catch {
    Write-Warning "Staging folder retained for inspection if created: $stage"
    throw
}
Write-Output "Installed optional native OpenPlugin: $target"
Write-Output "Runtime: $runtime"
Write-Output 'No processes were stopped. Load the plugin at the next safe iClone start. If Program Files access is denied, rerun this script with your approval as administrator.'
