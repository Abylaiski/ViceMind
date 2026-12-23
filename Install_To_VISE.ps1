<#
.SYNOPSIS
    Installs vicemind_bridge.asi and vicemind_world.luau into your VISE runtime directory.
.EXAMPLE
    .\Install_To_VISE.ps1 -ViseDir "C:\path\to\VISE"
#>
param(
    [Parameter(Mandatory = $false)]
    [string]$ViseDir = $env:VISE_DIR
)

$ErrorActionPreference = 'Stop'

if (-not $ViseDir -or -not (Test-Path $ViseDir)) {
    Write-Error "VISE directory not found. Pass -ViseDir 'C:\path\to\VISE' or set VISE_DIR."
    exit 1
}

$root   = $PSScriptRoot
$bridge = Join-Path $root 'bridge\vicemind_bridge.asi'
$luau   = Join-Path $root 'scripts\vicemind_world.luau'

if (-not (Test-Path $bridge)) {
    Write-Error "Built bridge not found at $bridge. Run 'cargo build --release' inside bridge\ first."
    exit 1
}

foreach ($sub in @('plugins', 'scripts')) {
    New-Item -ItemType Directory -Path (Join-Path $ViseDir $sub) -Force | Out-Null
}

Copy-Item $luau (Join-Path $ViseDir 'scripts\vicemind_world.luau') -Force
Write-Host "Installed scripts\vicemind_world.luau -> $ViseDir\scripts\vicemind_world.luau"

Copy-Item $bridge (Join-Path $ViseDir 'plugins\vicemind_bridge.asi') -Force
Write-Host "Installed plugins\vicemind_bridge.asi -> $ViseDir\plugins\vicemind_bridge.asi"
