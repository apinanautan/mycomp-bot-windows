# Optional iClone 8 OpenPlugin. No iClone installation is required to use Dino.
[CmdletBinding(SupportsShouldProcess=$true)]
param(
    [string]$OpenPlugin,
    [string]$DataDirectory,
    [switch]$EnableWrites,
    [switch]$DiscoverOnly,
    [switch]$Upgrade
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
function Get-NormalizedSourceHash([string]$Path) {
    $utf8 = [Text.UTF8Encoding]::new($false,$true)
    $text = [IO.File]::ReadAllText($Path,$utf8).Replace([string][char]13+[char]10,[string][char]10)
    $hash = [Security.Cryptography.SHA256]::Create()
    try { return ([BitConverter]::ToString($hash.ComputeHash($utf8.GetBytes($text)))).Replace('-','').ToLowerInvariant() }
    finally { $hash.Dispose() }
}
function Assert-OrdinaryItem([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) {
        throw "Refusing reparse point: $Path"
    }
}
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
    if (-not $Upgrade) {
        throw 'DinoNativeBridge already exists. Close iClone and use -Upgrade for a recognized read-only release; unrecognized files are never overwritten.'
    }
    foreach ($path in @($pluginRoot,$target,$configPath,$installedModule,$installedLoader)) {
        Assert-OrdinaryItem $path
    }
    if (($old.runtime_root -ne $runtime) -or ($old.allow_write -isnot [bool]) -or $old.allow_write -or
        (@($old.PSObject.Properties.Name | Sort-Object) -join ',') -ne 'allow_write,runtime_root') {
        throw 'Existing bridge configuration differs or enables writes. No settings changed.'
    }
    # Exact known source pairs from released tags v1.1.70 through v1.1.73, normalized LF.
    $known = @(
        '62243f8bb67c49f065d71ba0ec6b961707fc6f9069a6913ddba855f39fa56826:cd8e30ff670fcd370fb2d7f8e2a43d6fb6066ee003df7726f8977905acd83c23',
        '62243f8bb67c49f065d71ba0ec6b961707fc6f9069a6913ddba855f39fa56826:b254ec02f0aa2ad29dffd53d407b5cf8fe713ca72491ee84ee789fe3f9bf3d86',
        '0ff07c9310c929261bd0d68eab8898c2fafc50c28a66f6bfdfbebdfb8336e867:b254ec02f0aa2ad29dffd53d407b5cf8fe713ca72491ee84ee789fe3f9bf3d86'
    )
    $oldPair = (Get-NormalizedSourceHash $installedModule) + ':' + (Get-NormalizedSourceHash $installedLoader)
    if ($oldPair -notin $known) { throw 'Unrecognized or edited native bridge. No files changed.' }
    if (-not $PSCmdlet.ShouldProcess($target,'Upgrade recognized read-only native bridge')) { return }
    if (@(Get-Process -Name iClone -ErrorAction SilentlyContinue).Count) {
        throw 'Close iClone safely before upgrading its native bridge. No files changed.'
    }
    $stage = Join-Path $pluginRoot ('.DinoNativeBridge-upgrade-' + [Guid]::NewGuid().ToString('N'))
    $pairs = @(
        @{source=$module; destination=$installedModule; name='iclone_native.py'},
        @{source=$loader; destination=$installedLoader; name='main.py'}
    )
    $replaced = @()
    $rolledBack = $false
    $success = $false
    New-Item -ItemType Directory -Path $stage | Out-Null
    try {
        foreach ($pair in $pairs) {
            Copy-Item -LiteralPath $pair.source -Destination (Join-Path $stage $pair.name)
        }
        if (@(Get-Process -Name iClone -ErrorAction SilentlyContinue).Count) {
            throw 'iClone started before the upgrade. No files changed.'
        }
        if (((Get-NormalizedSourceHash $installedModule) + ':' + (Get-NormalizedSourceHash $installedLoader)) -ne $oldPair) {
            throw 'Installed files changed during the upgrade. No files changed.'
        }
        foreach ($pair in $pairs) {
            $new = Join-Path $stage $pair.name
            $rollback = Join-Path $stage ($pair.name + '.rollback')
            [IO.File]::Replace($new,$pair.destination,$rollback)
            $replaced += $pair
        }
        foreach ($pair in $pairs) {
            if ((Get-NormalizedSourceHash $pair.source) -ne (Get-NormalizedSourceHash $pair.destination)) {
                throw 'Installed source verification failed.'
            }
        }
        $success = $true
    } catch {
        $failure = $_
        try {
            for ($i = $replaced.Count-1; $i -ge 0; $i--) {
                $pair = $replaced[$i]
                $failedNew = Join-Path $stage ($pair.name + '.failed-new')
                [IO.File]::Replace((Join-Path $stage ($pair.name + '.rollback')),$pair.destination,$failedNew)
            }
            if (((Get-NormalizedSourceHash $installedModule) + ':' + (Get-NormalizedSourceHash $installedLoader)) -ne $oldPair) {
                throw 'Original source verification failed after rollback.'
            }
            $rolledBack = $true
        } catch {
            Write-Warning "Rollback incomplete; retain only this upgrade recovery directory: $stage"
            throw
        }
        throw $failure
    } finally {
        if ($success -or $rolledBack) {
            # Delete only this invocation's own temporary files, not arbitrary user data.
            foreach ($pair in $pairs) {
                foreach ($suffix in @('','.rollback','.failed-new')) {
                    $temp = Join-Path $stage ($pair.name + $suffix)
                    if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp -Force }
                }
            }
            if (@(Get-ChildItem -LiteralPath $stage -Force).Count -eq 0) { Remove-Item -LiteralPath $stage }
        }
    }
    Write-Output 'Upgraded verified read-only native bridge; existing configuration and extra files preserved.'
    return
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
