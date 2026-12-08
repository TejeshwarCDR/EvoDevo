<#
.SYNOPSIS
  Amendment 3 (F2) Windows-native campaign launcher. No WSL, no bash, no tmux.

.DESCRIPTION
  scripts\win\evodevo.ps1 launch -CampaignId ID -Config YAML -LocalConfig FILE
        [-Workers N] [-OutputRoot DIR] [-GraceS SEC] [-Resume] [-Rehearsal] [-DryRun]
      Starts the scheduler and then the watchdog as detached background
      processes (not tied to this console window; closing it does not stop
      them). Their output goes to results\a3\logs\<ID>\scheduler.log and
      watchdog.log. -DryRun prints the launch checklist, ending in
      "LAUNCH CHECKS: PASS" or "LAUNCH CHECKS: FAIL", and starts nothing.

  scripts\win\evodevo.ps1 status -CampaignId ID [-OutputRoot DIR] [-Watch SEC] [-Json]
      A console view refreshed every SEC seconds (default 30; 0 = once):
      the campaign dashboard, heartbeat age, scheduler and watchdog processes,
      and the last five notifications. Ctrl+C leaves the view; the campaign
      keeps running. -Json prints one JSON object and exits.

  scripts\win\evodevo.ps1 ctl <arguments>
      Passes the arguments unchanged to the control CLI
      (python -m evodevo.campaign.ctl). Use its long options
      (--campaign-id X), not a bare "--".

  Profile "windows": no CPU pinning, no power caps, one thread per worker
  (OMP, MKL, OpenBLAS, NumExpr, vecLib, torch), scheduler, workers and
  watchdog at BELOW_NORMAL priority, the scheduler and its workers in one
  kill-on-close Job Object.

  Relative paths given to -Config and -LocalConfig are resolved against the
  current directory, or against the repository root when they do not exist
  there. -OutputRoot is relative to the repository root (as in the bash
  launcher). The Python is .venv\Scripts\python.exe in the repository, or
  $env:EVODEVO_CAMPAIGN_PYTHON.

  Run control (F3): scripts\win\evodevo.ps1 ctl status|freeze|resume|drain|stop|stop-oa|
      resume-after-oa|light|normal --campaign-id ID   (ctl --help lists the options)
  Decisions (F6): scripts\win\evodevo.ps1 ctl export-decisions
      zips this machine's screen and bench decisions into results\a3\outbox\
  Emergency stop without ctl:
      python -m evodevo.platform stop --campaign-dir results\campaign\<ID> --kill
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [Parameter(Position = 0)][string]$Command = "help",
    [string]$CampaignId,
    [string]$Config,
    [string]$LocalConfig,
    [int]$Workers = 0,
    [string]$OutputRoot = "results/campaign",
    [int]$GraceS = 120,
    [int]$Watch = 30,
    [switch]$Resume,
    [switch]$Rehearsal,
    [switch]$DryRun,
    [switch]$Json,
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$CallerDir = (Get-Location).Path

function Fail([string]$Message) {
    [Console]::Error.WriteLine("error: $Message")
    exit 2
}

function Get-Python {
    if ($env:EVODEVO_CAMPAIGN_PYTHON) { return $env:EVODEVO_CAMPAIGN_PYTHON }
    $candidate = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $candidate)) {
        Fail "no Python at $candidate (create the venv as in docs\campaign_prep\a3\WINDOWS_SETUP.md, or set EVODEVO_CAMPAIGN_PYTHON)"
    }
    return $candidate
}

function Resolve-UserPath([string]$Path, [string]$Name) {
    if (-not $Path) { Fail "-$Name is required" }
    if ([System.IO.Path]::IsPathRooted($Path)) { $candidates = @($Path) }
    else { $candidates = @((Join-Path $CallerDir $Path), (Join-Path $RepoRoot $Path)) }
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) { return (Resolve-Path -LiteralPath $candidate).Path }
    }
    Fail "-$Name $Path does not exist"
}

function Set-RuntimeEnvironment {
    # One thread per worker; the entry point enforces the same before numpy/torch load.
    foreach ($name in @("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS",
                        "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")) {
        Set-Item -Path "Env:$name" -Value "1"
    }
    $env:MKL_DYNAMIC = "FALSE"
    $env:OMP_DYNAMIC = "FALSE"
    # UTF-8 mode: no locale code page for any text file.
    $env:PYTHONUTF8 = "1"
    $env:PYTHONIOENCODING = "utf-8"
    try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
}

# Runs Python in the repository root; its output streams straight through.
# The exit code is left in $script:PythonExit (a return value would capture the output).
$script:PythonExit = 0
function Invoke-Python([string[]]$Arguments) {
    Push-Location -LiteralPath $RepoRoot
    try {
        & $script:Python @Arguments
        $script:PythonExit = $LASTEXITCODE
    } finally {
        Pop-Location
    }
}

function Test-CampaignId {
    if (-not $CampaignId) { Fail "-CampaignId is required" }
    if ($CampaignId -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$') {
        Fail "campaign ID may hold only letters, digits, '.', '_' and '-'"
    }
}

function Show-Help {
    Get-Help -Full $PSCommandPath | Out-String | Write-Output
}

switch ($Command.ToLowerInvariant()) {
    "help" {
        Show-Help
        exit 0
    }
    "launch" {
        if ($Rest) { Fail "unexpected arguments: $($Rest -join ' ')" }
        Test-CampaignId
        $ConfigPath = Resolve-UserPath $Config "Config"
        $LocalPath = Resolve-UserPath $LocalConfig "LocalConfig"
        if ($GraceS -lt 0) { Fail "-GraceS must be a whole number of seconds" }
        $script:Python = Get-Python
        Set-RuntimeEnvironment
        if ($Workers -le 0) {
            Push-Location -LiteralPath $RepoRoot
            try { $Workers = [int](& $script:Python -m evodevo.campaign.a3_launch defaults --profile windows) }
            finally { Pop-Location }
            if ($LASTEXITCODE -ne 0 -or $Workers -le 0) { Fail "could not determine the default worker count" }
        }
        if ($DryRun) {
            $env:PYTHONDONTWRITEBYTECODE = "1"
            $arguments = @("-m", "evodevo.campaign.a3_launch", "checklist", "--profile", "windows",
                           "--campaign-id", $CampaignId, "--config", $ConfigPath, "--local-config", $LocalPath,
                           "--workers", "$Workers", "--cpu-profile", "unpinned", "--output-root", $OutputRoot,
                           "--python", $script:Python)
        } else {
            $arguments = @("-m", "evodevo.campaign.a3_launch", "launch-windows",
                           "--campaign-id", $CampaignId, "--config", $ConfigPath, "--local-config", $LocalPath,
                           "--workers", "$Workers", "--output-root", $OutputRoot, "--grace-s", "$GraceS",
                           "--python", $script:Python)
        }
        if ($Resume) { $arguments += "--resume" }
        if ($Rehearsal) { $arguments += "--rehearsal" }
        Invoke-Python $arguments
        exit $script:PythonExit
    }
    "status" {
        if ($Rest) { Fail "unexpected arguments: $($Rest -join ' ')" }
        Test-CampaignId
        if ($Watch -lt 0) { Fail "-Watch needs whole seconds" }
        $script:Python = Get-Python
        Set-RuntimeEnvironment
        $arguments = @("-m", "evodevo.campaign.a3_launch", "status", "--campaign-id", $CampaignId,
                       "--output-root", $OutputRoot, "--python", $script:Python)
        if ($Json) {
            $arguments += "--json"
            $Watch = 0
        }
        if ($Watch -eq 0) {
            Invoke-Python $arguments
            exit $script:PythonExit
        }
        while ($true) {
            $lines = @()
            Push-Location -LiteralPath $RepoRoot
            try { $lines = & $script:Python @arguments }
            finally { Pop-Location }
            Clear-Host
            Write-Output ("EvoDevo campaign {0} - {1} (refresh {2} s, Ctrl+C to leave; the campaign keeps running)" -f `
                $CampaignId, (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Watch)
            $lines | Write-Output
            Start-Sleep -Seconds $Watch
        }
    }
    "ctl" {
        $script:Python = Get-Python
        Set-RuntimeEnvironment
        Invoke-Python @("-c", "import importlib.util, sys; sys.exit(0 if importlib.util.find_spec('evodevo.campaign.ctl') else 3)")
        if ($script:PythonExit -ne 0) {
            Fail ("the control CLI (python -m evodevo.campaign.ctl) is added in F3 and is not in this checkout. " +
                  "To stop a campaign now: python -m evodevo.platform stop --campaign-dir results\campaign\<ID>")
        }
        $arguments = @("-m", "evodevo.campaign.ctl")
        if ($Rest) { $arguments += $Rest }
        Invoke-Python $arguments
        exit $script:PythonExit
    }
    default {
        Fail "unknown command '$Command' (launch, status, ctl or help)"
    }
}
