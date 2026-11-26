<#
.SYNOPSIS
  F10: copy this laptop's EvoDevo results to the backup folder now.

.DESCRIPTION
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\win\backup.ps1 [-LocalConfig FILE] [-Reason TEXT]

  Runs python -m evodevo.campaign.ctl backup with the repository's
  .venv\Scripts\python.exe (or $env:EVODEVO_CAMPAIGN_PYTHON):

  - copies results\a3\ and every Amendment 3 campaign folder
    results\campaign\a3-*\ into <backup_dir>\EvoDevo-<machine_id>\ with robocopy
    (backup_dir comes from campaign.local.yaml: the owner's OneDrive folder or a
    USB drive);
  - incremental: only new and changed files are copied;
  - it only reads the laptop's files and never deletes anything, on the laptop
    or in the backup (no /MIR, /PURGE or /MOV);
  - logs to results\a3\logs\backup.log and sends an ntfy message ("backup OK",
    or a HIGH "backup FAILED"); an unreachable backup folder is reported at
    most once a day;
  - never pauses, stops or changes a campaign.

  The same backup runs every day at 19:00 (scheduled task "EvoDevo backup",
  installed by install.ps1) and from the "EvoDevo Backup now" desktop shortcut.

  Exit status: 0 copied, 1 failed or unreachable, 2 not run (another backup is
  running). -Robocopy is a test hook (a stand-in for robocopy.exe).
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$LocalConfig = "",
    [string]$Reason = "backup.ps1",
    [string]$Robocopy = ""
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Python = $env:EVODEVO_CAMPAIGN_PYTHON
if (-not $Python) { $Python = Join-Path $RepoRoot ".venv\Scripts\python.exe" }
if (-not (Test-Path -LiteralPath $Python)) {
    [Console]::Error.WriteLine("error: no Python at $Python (install.ps1 creates .venv; or set EVODEVO_CAMPAIGN_PYTHON)")
    exit 2
}
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$Arguments = @("-m", "evodevo.campaign.ctl", "backup", "--reason", $Reason, "--repo-root", $RepoRoot)
if ($LocalConfig) { $Arguments += @("--local-config", $LocalConfig) }
if ($Robocopy) { $Arguments += @("--robocopy", $Robocopy) }

Push-Location -LiteralPath $RepoRoot
try {
    & $Python @Arguments
    $Code = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $Code
