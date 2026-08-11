[CmdletBinding()]
param(
    [string]$HermesHome = "",
    [string]$ProfileHome = "",
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[Console]::OutputEncoding = $Utf8NoBom
$OutputEncoding = $Utf8NoBom
$RepositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

if (-not $HermesHome) {
    if ($env:HERMES_HOME) {
        $HermesHome = $env:HERMES_HOME
    } else {
        $HermesHome = Join-Path $env:LOCALAPPDATA "hermes"
    }
}

$HermesHome = [System.IO.Path]::GetFullPath($HermesHome)
$HermesSource = Join-Path $HermesHome "hermes-agent"
if (Test-Path (Join-Path $HermesHome "plugins\context_engine")) {
    $HermesSource = $HermesHome
}
if (-not (Test-Path (Join-Path $HermesSource "plugins\context_engine"))) {
    throw "Hermes source checkout not found. Expected <HermesHome>\hermes-agent\plugins\context_engine or <HermesHome>\plugins\context_engine: $HermesHome"
}

$HermesSource = (Resolve-Path $HermesSource).Path
$PluginRoot = (Resolve-Path (Join-Path $HermesSource "plugins")).Path
$Timestamp = Get-Date -Format "yyyyMMdd-HHmmssfff"

function Install-PluginDirectory {
    param([string]$Source, [string]$Target)
    if (-not (Test-Path $Source)) {
        throw "Plugin source does not exist: $Source"
    }
    $TargetParent = [System.IO.Path]::GetFullPath((Split-Path $Target -Parent))
    if (-not $TargetParent.StartsWith($PluginRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to install outside Hermes plugins directory: $Target"
    }
    Write-Host "Install $Source -> $Target"
    if ($DryRun) { return }
    New-Item -ItemType Directory -Force -Path $TargetParent | Out-Null
    if (Test-Path $Target) {
        $Backup = "$Target.backup-$Timestamp"
        Move-Item -LiteralPath $Target -Destination $Backup
        Write-Host "Backed up existing plugin to $Backup"
    }
    Copy-Item -LiteralPath $Source -Destination $Target -Recurse
    Get-ChildItem -LiteralPath $Target -Directory -Filter "__pycache__" -Recurse -ErrorAction SilentlyContinue |
        Remove-Item -Recurse -Force
}

Install-PluginDirectory `
    -Source (Join-Path $RepositoryRoot "plugins\context_engine\coc_frame") `
    -Target (Join-Path $HermesSource "plugins\context_engine\coc_frame")
Install-PluginDirectory `
    -Source (Join-Path $RepositoryRoot "plugins\coc_delivery_guard") `
    -Target (Join-Path $HermesSource "plugins\coc_delivery_guard")

if ($ProfileHome) {
    $ProfileHome = [System.IO.Path]::GetFullPath($ProfileHome)
    $SoulTarget = Join-Path $ProfileHome "SOUL.md"
    Write-Host "Install dedicated CoC SOUL $RepositoryRoot\SOUL.md -> $SoulTarget"
    if (-not $DryRun) {
        New-Item -ItemType Directory -Force -Path $ProfileHome | Out-Null
        if (Test-Path $SoulTarget) {
            Copy-Item -LiteralPath $SoulTarget -Destination "$SoulTarget.backup-$Timestamp"
        }
        Copy-Item -LiteralPath (Join-Path $RepositoryRoot "SOUL.md") -Destination $SoulTarget -Force
    }
}

$RuntimeDirectories = @(
    "coc\mod",
    "coc\rules",
    "coc\build\guides",
    "coc\saves\characters",
    "coc\saves\sessions",
    "coc\references"
)
foreach ($Relative in $RuntimeDirectories) {
    $Path = Join-Path $RepositoryRoot $Relative
    Write-Host "Ensure runtime directory $Path"
    if (-not $DryRun) { New-Item -ItemType Directory -Force -Path $Path | Out-Null }
}

Write-Host ""
Write-Host "Plugin files are ready. Merge examples/hermes-config-coc-frame.yaml into the active Hermes config, then enable the guard:"
Write-Host "  hermes plugins enable coc-delivery-guard"
Write-Host "Set Hermes cwd to: $RepositoryRoot"
Write-Host "Or set COC_ROOT to: $(Join-Path $RepositoryRoot 'coc')"
Write-Host "Restart Hermes after changing the configuration. The installer never edits config.yaml."
if (-not $ProfileHome) { Write-Host "Tip: pass -ProfileHome <profile directory> to install the current CoC-only SOUL.md into that profile." }
Write-Host "Run: python coc/scripts/doctor.py --root `"$(Join-Path $RepositoryRoot 'coc')`""
if ($DryRun) { Write-Host "Dry run complete; no files were changed." }
