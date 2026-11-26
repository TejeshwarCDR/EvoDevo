<#
.SYNOPSIS
  F7: what each EvoDevo desktop shortcut runs (install.ps1 creates them).

.DESCRIPTION
  scripts\win\evodevo_button.ps1 -Action status|freeze|resume|light|stop-oa|resume-after-oa|backup [-NoPause]

  Opens a console, runs scripts\win\evodevo_actions.py ACTION with the
  repository's .venv\Scripts\python.exe (or $env:EVODEVO_CAMPAIGN_PYTHON),
  shows the result in plain words and waits for Enter, so the owner can read
  it. "status" keeps refreshing every 30 seconds until the window is closed.
  Closing any of these windows never stops or changes a campaign.

  Exit status: that of evodevo_actions.py (0 done, 1 failed, 2 refused).
  -NoPause skips the final "Press Enter" (tests).
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("status", "freeze", "resume", "light", "stop-oa", "resume-after-oa", "backup")]
    [string]$Action,
    [int]$Watch = 30,
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Titles = @{
    "status"          = "EvoDevo Status"
    "freeze"          = "EvoDevo Freeze"
    "resume"          = "EvoDevo Resume"
    "light"           = "EvoDevo Light mode"
    "stop-oa"         = "EvoDevo Stop for OA or shutdown"
    "resume-after-oa" = "EvoDevo Resume after OA"
    "backup"          = "EvoDevo Backup now"
}

function Finish([int]$Code) {
    if (-not $NoPause) {
        Write-Host ""
        [void](Read-Host "Press Enter to close this window")
    }
    exit $Code
}

try { $Host.UI.RawUI.WindowTitle = $Titles[$Action] } catch { }
Write-Host $Titles[$Action] -ForegroundColor Cyan
Write-Host ("-" * 60)

$Python = $env:EVODEVO_CAMPAIGN_PYTHON
if (-not $Python) {
    $Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"
}
if (-not (Test-Path -LiteralPath $Python)) {
    Write-Host "EvoDevo is not installed correctly on this laptop (no Python at $Python)." -ForegroundColor Red
    Write-Host "Nothing was changed. Call Tejeshwar." -ForegroundColor Red
    Finish 1
}
$Script = Join-Path $RepoRoot "scripts\win\evodevo_actions.py"
$Arguments = @($Script, $Action)
if ($Action -eq "status") { $Arguments += @("--watch", "$Watch") }

Push-Location $RepoRoot
try {
    & $Python @Arguments
    $Code = $LASTEXITCODE
} finally {
    Pop-Location
}

Write-Host ("-" * 60)
if ($Code -eq 0) {
    Write-Host "DONE." -ForegroundColor Green
} elseif ($Code -eq 2) {
    Write-Host "NOT DONE: the lines above say why. Nothing is broken." -ForegroundColor Yellow
} else {
    Write-Host "SOMETHING WENT WRONG (exit $Code). Take a photo of this window and call Tejeshwar." -ForegroundColor Red
}
Finish $Code
